import asyncio
import logging
import random
import re
import string
import time as _time
from collections import OrderedDict
from datetime import datetime, timedelta
from typing import Optional

import aiohttp
from bs4 import BeautifulSoup
from pyrogram import enums
from pyrogram.errors import UserNotParticipant
from pyrogram.types import InlineKeyboardButton, InlineKeyboardMarkup

from Script import script
from database.users_chats_db import DEFAULT_BOT_SETTINGS, IST, db, ist_now
from info import (
    ADMINS,
    AUTH_CHANNEL,
    CHANNELS,
    LOG_CHANNEL,
    SUPPORT_CHAT,
    UPDATE_CHANNEL,
)

logger = logging.getLogger(__name__)
logger.setLevel(logging.INFO)


class TTLCache:
    """Bounded in-memory TTL cache backed by OrderedDict (no external deps)."""

    def __init__(self, maxsize: int = 1000, ttl: int = 600):
        self.maxsize = maxsize
        self.ttl = ttl
        self._store = OrderedDict()

    def _evict_expired(self, now: float):
        expired = [k for k, (_, exp) in self._store.items() if exp <= now]
        for k in expired:
            self._store.pop(k, None)

    def get(self, key, default=None):
        item = self._store.get(key)
        if item is None:
            return default
        value, exp = item
        if exp <= _time.monotonic():
            self._store.pop(key, None)
            return default
        self._store.move_to_end(key)
        return value

    def __setitem__(self, key, value):
        now = _time.monotonic()
        if key in self._store:
            self._store.move_to_end(key)
        self._store[key] = (value, now + self.ttl)
        if len(self._store) > self.maxsize:
            self._evict_expired(now)
            while len(self._store) > self.maxsize:
                self._store.popitem(last=False)

    def __contains__(self, key):
        return self.get(key) is not None

    def pop(self, key, default=None):
        item = self._store.pop(key, None)
        if item is None:
            return default
        value, exp = item
        if exp <= _time.monotonic():
            return default
        return value

    def clear(self):
        self._store.clear()


TOKENS = TTLCache(maxsize=5000, ttl=12 * 3600)
SUB_CACHE = TTLCache(maxsize=5000, ttl=60)
SPELL_CACHE = TTLCache(maxsize=1000, ttl=3600)
_gagala_blocked_until = 0.0

LANGUAGE_ALERTS = {
    "hin": "कॉपीराइट के कारण फ़ाइल 10 मिनट में डिलीट हो जाएगी, इसे Saved Messages में सुरक्षित करें!",
    "mar": "कॉपीराइट मुळे ही फाइल 10 मिनिटांत डिलिट केली जाईल, Saved Messages मध्ये पाठवून डाउनलोड करा.",
    "tel": "కాపీరైట్ కారణంగా ఈ ఫైల్ 10 నిమిషాల్లో తొలగిపోతుంది, సేవ్డ్ సందేశాలలో పంపించండి!",
}

_SPELL_CLEAN_RE = re.compile(
    r"\b(pl(i|e)*?(s|z+|ease|se|ese)|((send|snd|giv(e)?|gib)(\sme)?)|movie(s)?|new|latest|"
    r"br((o|u)h?)*|h(e|a)?(l)*(o)*|file|find|full\smovie|any(one)|with\ssubtitle(s)?)",
    re.IGNORECASE,
)
_SPELL_SITE_RE = re.compile(r".*(imdb|wikipedia).*", re.IGNORECASE)
_SPELL_STRIP_RE = re.compile(
    r'\b(\-([a-zA-Z-\s])\-\simdb|(\-\s)?imdb|(\-\s)?wikipedia|\(|\)|\-|reviews|full|all|episode(s)?|film|movie|series)',
    re.IGNORECASE,
)

_http_session: Optional[aiohttp.ClientSession] = None


class temp(object):
    BANNED_USERS = set()
    BANNED_CHATS = set()
    ME = None
    U_NAME = None
    B_NAME = None
    USERS_CANCEL = False
    GROUPS_CANCEL = False
    SETTINGS = TTLCache(maxsize=1000, ttl=3600)
    VERIFY = TTLCache(maxsize=5000, ttl=12 * 3600)
    BOT_SETTINGS = dict(DEFAULT_BOT_SETTINGS)


async def get_http_session() -> aiohttp.ClientSession:
    """Return a shared aiohttp session with a sensible timeout."""
    global _http_session
    if _http_session is None or _http_session.closed:
        _http_session = aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=10))
    return _http_session


async def close_http_session():
    """Close the shared aiohttp session cleanly on shutdown."""
    global _http_session
    if _http_session is not None and not _http_session.closed:
        await _http_session.close()
        _http_session = None


async def safe_delete(message, delay: int = 0):
    """Safely delete a message after an optional delay."""
    if message is None:
        return
    if delay > 0:
        await asyncio.sleep(delay)
    try:
        await message.delete()
    except Exception:
        pass


async def _ensure_user_doc(user):
    """Insert user doc if missing without issuing extra Telegram API calls."""
    if not await db.is_user_exist(user.id):
        await db.add_user(user.id, user.first_name or "User")


async def add_new_user(client, user):
    now = ist_now()
    today = now.date()
    time_str = now.strftime('%I:%M:%S %p')
    await db.add_user(user.id, user.first_name or "User")
    total_users = await db.total_users_count()
    daily_users = await db.daily_users_count(today)
    username = f"@{user.username}" if user.username else "N/A"
    try:
        await client.send_message(
            LOG_CHANNEL,
            script.LOG_TEXT_P.format(
                a=user.id,
                b=user.mention,
                c=username,
                d=total_users,
                e=daily_users,
                f=str(today),
                g=time_str,
                h=temp.U_NAME,
            ),
        )
    except Exception as e:
        logger.warning(f"Failed to send new user log: {e}")


async def is_subscribed(bot, query):
    if not AUTH_CHANNEL:
        return True
    if not getattr(query, "from_user", None):
        return False
    uid = query.from_user.id
    cached = SUB_CACHE.get(uid)
    if cached is not None:
        return cached
    try:
        user = await bot.get_chat_member(AUTH_CHANNEL, uid)
    except UserNotParticipant:
        SUB_CACHE[uid] = False
        return False
    except Exception as e:
        logger.warning(f"Error checking subscription: {e}")
        return False
    result = user.status != enums.ChatMemberStatus.BANNED
    if result:
        SUB_CACHE[uid] = True
    return result


async def search_gagala(text):
    global _gagala_blocked_until
    now = _time.monotonic()
    if now < _gagala_blocked_until:
        return []
    headers = {
        'User-Agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 '
                      '(KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36'
    }
    url = 'https://www.google.com/search'
    try:
        session = await get_http_session()
        async with session.get(url, params={'q': text}, headers=headers) as response:
            if response.status == 429:
                _gagala_blocked_until = _time.monotonic() + 900  # 15-min cooldown
                logger.warning("Google search returned 429; pausing spell-check requests for 15 minutes.")
                return []
            response.raise_for_status()
            html = await response.text()
            soup = BeautifulSoup(html, 'html.parser')
            return [title.get_text() for title in soup.find_all('h3')]
    except Exception as e:
        logger.error(f"Error in search_gagala: {e}")
        return []


async def get_spell_suggestions(raw_text: str):
    """Shared spell-check lookup with RAM cache and single-query lookup."""
    query = _SPELL_CLEAN_RE.sub("", raw_text).strip()
    if not query or len(query) < 2:
        return []
    cache_key = query.lower()
    cached = SPELL_CACHE.get(cache_key)
    if cached is not None:
        return cached
    g_s = await search_gagala(f"{query} movie")
    if not g_s:
        return []
    gs = [item for item in g_s if _SPELL_SITE_RE.match(item)]
    parsed = [_SPELL_STRIP_RE.sub('', item).strip() for item in gs]
    suggestions = list(dict.fromkeys(m for m in parsed if m))[:3]
    SPELL_CACHE[cache_key] = suggestions
    return suggestions


async def get_settings(group_id):
    settings = temp.SETTINGS.get(group_id)
    if not settings:
        settings = await db.get_settings(group_id)
        temp.SETTINGS[group_id] = settings
    return settings


async def save_group_settings(group_id, key, value):
    current = dict(await get_settings(group_id))
    current[key] = value
    temp.SETTINGS[group_id] = current
    await db.update_settings(group_id, current)


def get_size(size):
    """Get size in readable format"""
    units = ["Bytes", "KB", "MB", "GB", "TB", "PB", "EB"]
    size = float(size)
    i = 0
    while size >= 1024.0 and i < len(units) - 1:
        i += 1
        size /= 1024.0
    return "%.2f %s" % (size, units[i])


async def send_verification_log(bot, user, date_temp, time_temp):
    try:
        if isinstance(user, int):
            user = await bot.get_users(user)
        log_message = (
            f"#VerificationLog:\nUser ID: {user.id}\nUser Name: {user.mention}\n"
            f"Date: {date_temp}\nTime: {time_temp}"
        )
        await bot.send_message(LOG_CHANNEL, log_message)
    except Exception as e:
        logger.warning(f"Failed to send verification log: {e}")


async def update_verify_status(bot, user, date_temp, time_temp):
    userid = user if isinstance(user, int) else user.id
    status = dict(await get_verify_status(userid))
    status["date"] = date_temp
    status["time"] = time_temp
    temp.VERIFY[userid] = status
    await db.update_verification(userid, date_temp, time_temp)
    await send_verification_log(bot, user, date_temp, time_temp)


async def verify_user(bot, user, token):
    if isinstance(user, int):
        user = await bot.get_users(user)
    await _ensure_user_doc(user)
    TOKENS[user.id] = {token: True}
    expiry = ist_now() + timedelta(hours=12)
    date_var = expiry.strftime("%Y-%m-%d")
    time_var = expiry.strftime("%H:%M:%S")
    await update_verify_status(bot, user, date_var, time_var)


async def check_token(bot, user, token):
    if isinstance(user, int):
        user = await bot.get_users(user)
    await _ensure_user_doc(user)
    user_tokens = TOKENS.get(user.id)
    if user_tokens and token in user_tokens:
        return not user_tokens[token]
    return False


async def get_verify_shorted_link(num, link):
    from info import SHORTLINK_API, SHORTLINK_URL, VERIFY2_API, VERIFY2_URL
    if int(num) == 1:
        api_key = SHORTLINK_API
        domain = SHORTLINK_URL
    else:
        api_key = VERIFY2_API
        domain = VERIFY2_URL

    if link.startswith("http://"):
        link = "https://" + link[7:]

    if not api_key or not domain:
        logger.error("Shortlink API key or domain is not configured.")
        return None

    session = await get_http_session()
    if domain == "api.shareus.in":
        url = f"https://{domain}/shortLink"
        params = {"token": api_key, "format": "json", "link": link}
        try:
            async with session.get(url, params=params, raise_for_status=True) as response:
                data = await response.json(content_type=None)
                if data.get("status") == "success" and data.get("shortlink"):
                    return data["shortlink"]
                logger.error(f"Shortlink error ({domain}): {data.get('message')}")
                return None
        except Exception as e:
            logger.error(f"Shortlink request failed ({domain}): {e}")
            return None

    url = f"https://{domain}/api"
    params = {'api': api_key, 'url': link}
    try:
        async with session.get(url, params=params, raise_for_status=True) as response:
            data = await response.json(content_type=None)
            if data.get("status") == "success" and data.get("shortenedUrl"):
                return data["shortenedUrl"]
            logger.error(f"Shortlink error ({domain}): {data.get('message')}")
            return None
    except Exception as e:
        logger.error(f"Shortlink request failed ({domain}): {e}")
        return None


def _parse_verify_datetime(status) -> datetime:
    """Parse stored verification date/time into a timezone-aware IST datetime."""
    date_var = status.get("date", "1999-12-31")
    time_var = status.get("time", "23:59:59")
    try:
        naive = datetime.strptime(f"{date_var} {time_var}", "%Y-%m-%d %H:%M:%S")
        return IST.localize(naive)
    except Exception:
        return IST.localize(datetime(1999, 12, 31, 23, 59, 59))


async def get_token(bot, user, link, fileid):
    if isinstance(user, int):
        user = await bot.get_users(user)
    await _ensure_user_doc(user)
    token = ''.join(random.choices(string.ascii_letters + string.digits, k=7))
    TOKENS[user.id] = {token: False}
    url = f"{link}verify-{user.id}-{token}-{fileid}"
    status = await get_verify_status(user.id)
    last_verified_date = (_parse_verify_datetime(status) - timedelta(hours=12)).date()
    curr_date = ist_now().date()
    vr_num = 2 if last_verified_date == curr_date else 1
    return await get_verify_shorted_link(vr_num, url)


async def get_verify_status(userid):
    status = temp.VERIFY.get(userid)
    if not status:
        status = await db.get_verified(userid)
        temp.VERIFY[userid] = status
    return status


async def check_verification(bot, user):
    if isinstance(user, int):
        user = await bot.get_users(user)
    await _ensure_user_doc(user)
    status = await get_verify_status(user.id)
    expiry = _parse_verify_datetime(status)
    return expiry >= ist_now()


def build_home_screen(user):
    """Return separate home text and inline buttons for admins vs normal users."""
    if user and user.id in ADMINS:
        text = script.ADMIN_START_TXT.format(user.mention, temp.U_NAME, temp.B_NAME)
        buttons = [
            [
                InlineKeyboardButton('📊 Bot Stats', callback_data='admin_stats'),
                InlineKeyboardButton('⚙️ Bot Settings', callback_data='admin_settings'),
            ],
            [
                InlineKeyboardButton('🧹 DB Clean', callback_data='admin_dbclean'),
                InlineKeyboardButton('🛠 Admin Commands', callback_data='admin_cmds'),
            ],
            [
                InlineKeyboardButton('ℹ️ Help', callback_data='help'),
                InlineKeyboardButton('😊 About', callback_data='about'),
            ],
            [InlineKeyboardButton('➕ Add Me To Your Groups ➕', url=f'http://t.me/{temp.U_NAME}?startgroup=true')],
        ]
        return text, InlineKeyboardMarkup(buttons)

    mention = user.mention if user else "User"
    text = script.START_TXT.format(mention, temp.U_NAME, temp.B_NAME)
    buttons = [
        [InlineKeyboardButton('➕ Add Me To Your Groups ➕', url=f'http://t.me/{temp.U_NAME}?startgroup=true')],
        [
            InlineKeyboardButton('ℹ️ Help', callback_data='help'),
            InlineKeyboardButton('😊 About', callback_data='about'),
        ],
        [
            InlineKeyboardButton('🔐 Verify Status', callback_data='user_verify_status'),
            InlineKeyboardButton('📢 Updates', url=UPDATE_CHANNEL),
        ],
        [InlineKeyboardButton('💬 Support', url=SUPPORT_CHAT)],
    ]
    return text, InlineKeyboardMarkup(buttons)


def get_bot_setting(key: str, default=None):
    """Read a global bot setting (UPPERCASE key) from RAM cache."""
    upper_key = str(key).upper()
    if upper_key in temp.BOT_SETTINGS:
        return temp.BOT_SETTINGS[upper_key]
    return DEFAULT_BOT_SETTINGS.get(upper_key, default)


async def refresh_bot_settings() -> dict:
    """Load global CAPS bot settings from MongoDB into RAM."""
    temp.BOT_SETTINGS = await db.get_bot_settings()
    return temp.BOT_SETTINGS


async def set_bot_setting(key: str, value):
    """Persist an UPPERCASE bot setting to MongoDB and update RAM immediately."""
    upper_key = str(key).upper()
    temp.BOT_SETTINGS[upper_key] = value
    await db.update_bot_setting(upper_key, value)


def is_maintenance_active(user_id: Optional[int] = None) -> bool:
    """Return True if MAINTENANCE_MODE is ON and user is not an admin."""
    if not get_bot_setting('MAINTENANCE_MODE', False):
        return False
    if user_id and user_id in ADMINS:
        return False
    return True


def build_admin_settings_text() -> str:
    """Return safe, non-secret live bot configuration summary for admins."""
    def _st(k):
        return "ON" if get_bot_setting(k, False) else "OFF"

    inline_mode = "PUBLIC" if get_bot_setting('INLINE_PUBLIC', True) else "ADMIN ONLY"
    return (
        "<b>⚙️ Bot Settings Panel (v5.0)</b>\n"
        "<i>Tap any button below to toggle ON / OFF (stored in CAPS in DB):</i>\n\n"
        f"• <b>IS_VERIFY:</b> <code>{_st('IS_VERIFY')}</code> | <b>PM_FILTER_ON:</b> <code>{_st('PM_FILTER_ON')}</code>\n"
        f"• <b>USE_CAPTION_FILTER:</b> <code>{_st('USE_CAPTION_FILTER')}</code> | <b>PROTECT_CONTENT:</b> <code>{_st('PROTECT_CONTENT')}</code>\n"
        f"• <b>SINGLE_BUTTON:</b> <code>{_st('SINGLE_BUTTON')}</code> | <b>SPELL_CHECK_REPLY:</b> <code>{_st('SPELL_CHECK_REPLY')}</code>\n"
        f"• <b>AUTO_DELETE:</b> <code>{_st('AUTO_DELETE')}</code> | <b>P_TTI_SHOW_OFF:</b> <code>{_st('P_TTI_SHOW_OFF')}</code>\n"
        f"• <b>MELCOW_NEW_USERS:</b> <code>{_st('MELCOW_NEW_USERS')}</code> | <b>MAINTENANCE_MODE:</b> <code>{_st('MAINTENANCE_MODE')}</code>\n"
        f"• <b>AUTO_PROMO:</b> <code>{_st('AUTO_PROMO')}</code> | <b>NEW_FILE_NOTIFY:</b> <code>{_st('NEW_FILE_NOTIFY')}</code>\n"
        f"• <b>INLINE_PUBLIC:</b> <code>{inline_mode}</code> | <b>DELETE_DELAY_MIN:</b> <code>{get_bot_setting('DELETE_DELAY_MIN', 10)} min</code>\n"
        f"• <b>Force-Sub:</b> <code>{AUTH_CHANNEL or 'OFF'}</code> | <b>Channels:</b> <code>{len(CHANNELS)}</code>"
    )


def build_admin_settings_markup() -> InlineKeyboardMarkup:
    """Build 1-tap toggle keyboard for all CAPS bot settings."""
    def _btn(label: str, key: str):
        icon = "✅" if get_bot_setting(key, False) else "❌"
        return InlineKeyboardButton(f"{icon} {label}", callback_data=f"bset#toggle#{key}")

    delay = get_bot_setting('DELETE_DELAY_MIN', 10)
    inline_btn_text = "🌐 Inline: Public" if get_bot_setting('INLINE_PUBLIC', True) else "🔒 Inline: Admin"
    return InlineKeyboardMarkup([
        [_btn("IS_VERIFY", "IS_VERIFY"), _btn("PM_FILTER_ON", "PM_FILTER_ON")],
        [_btn("CAPTION_FILTER", "USE_CAPTION_FILTER"), _btn("PROTECT_CONTENT", "PROTECT_CONTENT")],
        [_btn("SINGLE_BUTTON", "SINGLE_BUTTON"), _btn("SPELL_CHECK", "SPELL_CHECK_REPLY")],
        [_btn("AUTO_DELETE", "AUTO_DELETE"), _btn("P_TTI_SHOW_OFF", "P_TTI_SHOW_OFF")],
        [_btn("WELCOME", "MELCOW_NEW_USERS"), _btn("MAINTENANCE", "MAINTENANCE_MODE")],
        [_btn("AUTO_PROMO", "AUTO_PROMO"), _btn("NEW_FILE_NOTIFY", "NEW_FILE_NOTIFY")],
        [
            InlineKeyboardButton(inline_btn_text, callback_data="bset#toggle#INLINE_PUBLIC"),
            InlineKeyboardButton(f"⏱ Delay: {delay}m", callback_data="bset#cycle#DELETE_DELAY_MIN"),
        ],
        [
            InlineKeyboardButton("📢 Send Promo Now", callback_data="bset#promo_now#0"),
            InlineKeyboardButton("🔄 Reset Defaults", callback_data="bset#reset#0"),
        ],
        [InlineKeyboardButton("🏠 Admin Home", callback_data="start")],
    ])
