"""Shared helpers: access control, escaping, delivery, deletion worker,
verification, shortlinks and one shared HTTP session.
"""

import asyncio
import heapq
import itertools
import logging
import re
import time
import unicodedata
from datetime import datetime, timedelta, timezone
from html import escape
from typing import Any
from urllib.parse import urlparse

import aiohttp
import pytz
from bs4 import BeautifulSoup
from cachetools import TTLCache
from pyrogram import enums
from pyrogram.enums import ChatMemberStatus
from pyrogram.errors import (
    ChannelPrivate,
    FloodWait,
    MessageDeleteForbidden,
    MessageIdInvalid,
    PeerIdInvalid,
    UserNotParticipant,
)
from pyrogram.types import InlineKeyboardButton, Message

from database.ia_filterdb import FileDoc, refresh_file_id
from database.session_db import create_verify_token
from database.users_chats_db import db
from info import (
    ADMIN_CACHE_TTL,
    ADMINS,
    ALLOWED_SHORTENER_HOSTS,
    AUTH_CHANNEL,
    AUTH_USERS,
    CUSTOM_FILE_CAPTION,
    HOW_TO_VERIFY,
    IS_VERIFY,
    MAX_LIST_ELM,
    MAX_QUERY_LENGTH,
    SHORTLINK_API,
    SHORTLINK_URL,
    TIMEZONE,
    VERIFY_HOURS,
    VERIFY2_API,
    VERIFY2_URL,
)

logger = logging.getLogger(__name__)

TZ = pytz.timezone(TIMEZONE)

SETTINGS_CACHE: TTLCache = TTLCache(maxsize=5_000, ttl=300)
ADMIN_CACHE: TTLCache = TTLCache(maxsize=50_000, ttl=ADMIN_CACHE_TTL)
SPAM_CACHE: TTLCache = TTLCache(maxsize=50_000, ttl=120)

_http_session: aiohttp.ClientSession | None = None
_delete_heap: list[tuple[float, int, Any]] = []
_delete_counter = itertools.count()
_delete_event = asyncio.Event()
_workers: list[asyncio.Task] = []


class temp:
    BANNED_USERS: set[int] = set()
    BANNED_CHATS: set[int] = set()
    ME: int | None = None
    U_NAME: str | None = None
    B_NAME: str | None = None
    MAINTENANCE_MODE: bool = False
    USERS_CANCEL: bool = False
    GROUPS_CANCEL: bool = False


# --------------------------------------------------------------------------- #
# Formatting
# --------------------------------------------------------------------------- #
def esc(value: Any) -> str:
    """Escape anything before it goes into an HTML-parsed Telegram message."""
    return escape(str(value if value is not None else ""), quote=False)


def get_size(size: Any) -> str:
    units = ["B", "KB", "MB", "GB", "TB", "PB"]
    try:
        size = float(size or 0)
    except (TypeError, ValueError):
        return "0 B"
    index = 0
    while size >= 1024 and index < len(units) - 1:
        size /= 1024
        index += 1
    return f"{size:.2f} {units[index]}"


def humanbytes(size: Any) -> str:
    return get_size(size)


def truncate(value: str, limit: int) -> str:
    value = value or ""
    return value if len(value) <= limit else value[: limit - 1] + "…"


def button_label(file_name: str, size: str, limit: int = 55) -> str:
    prefix = f"[{size}] "
    return prefix + truncate(file_name or "Unknown", max(1, limit - len(prefix)))


def normalise_query(value: str | None) -> str:
    if not value:
        return ""
    value = unicodedata.normalize("NFKC", str(value))
    return re.sub(r"\s+", " ", value).strip()[:MAX_QUERY_LENGTH]


def list_to_str(items) -> str:
    if not items:
        return "N/A"
    if MAX_LIST_ELM:
        items = items[: int(MAX_LIST_ELM)]
    return ", ".join(str(item) for item in items)


def local_now() -> datetime:
    return datetime.now(TZ)


def day_bounds_utc(local_day: datetime | None = None) -> tuple[datetime, datetime]:
    """Start and end of a local calendar day, expressed in UTC."""
    local_day = local_day or local_now()
    start_local = TZ.localize(datetime.combine(local_day.date(), datetime.min.time()))
    start_utc = start_local.astimezone(timezone.utc)
    return start_utc, start_utc + timedelta(days=1)


def format_file_caption(template: str, file: FileDoc) -> str:
    """Escape first, format second, so '<' in a filename never breaks parsing."""
    try:
        caption = template.format(
            file_name=esc(file.file_name),
            file_size=esc(get_size(file.file_size)),
            file_caption=esc(file.caption or ""),
        )
    except (KeyError, IndexError, ValueError):
        logger.warning("Bad caption template, falling back to file name")
        caption = f"<code>{esc(file.file_name)}</code>"
    return truncate(caption, 1024)


# --------------------------------------------------------------------------- #
# HTTP
# --------------------------------------------------------------------------- #
async def get_http_session() -> aiohttp.ClientSession:
    global _http_session
    if _http_session is None or _http_session.closed:
        _http_session = aiohttp.ClientSession(
            timeout=aiohttp.ClientTimeout(total=12),
            headers={"User-Agent": "TrueBot/5.1 (+https://t.me)"},
        )
    return _http_session


async def close_http_session() -> None:
    global _http_session
    if _http_session and not _http_session.closed:
        await _http_session.close()
    _http_session = None


# --------------------------------------------------------------------------- #
# Deletion worker (replaces one sleeping task per message)
# --------------------------------------------------------------------------- #
async def schedule_delete(message, delay: int = 0) -> None:
    if message is None:
        return
    if delay <= 0:
        await safe_delete(message)
        return
    heapq.heappush(_delete_heap, (time.monotonic() + delay, next(_delete_counter), message))
    _delete_event.set()


async def safe_delete(message) -> None:
    try:
        await message.delete()
    except FloodWait as error:
        await asyncio.sleep(error.value)
        try:
            await message.delete()
        except Exception:
            logger.debug("Retry delete failed", exc_info=True)
    except (MessageDeleteForbidden, MessageIdInvalid, ChannelPrivate):
        logger.debug("Message already gone or not deletable")
    except Exception:
        logger.exception("Unexpected deletion failure")


async def _deletion_worker() -> None:
    while True:
        try:
            if not _delete_heap:
                _delete_event.clear()
                await _delete_event.wait()
                continue
            due, _, message = _delete_heap[0]
            wait = due - time.monotonic()
            if wait > 0:
                try:
                    await asyncio.wait_for(_delete_event.wait(), timeout=wait)
                    _delete_event.clear()
                    continue
                except asyncio.TimeoutError:
                    pass
            heapq.heappop(_delete_heap)
            await safe_delete(message)
        except asyncio.CancelledError:
            raise
        except Exception:
            logger.exception("Deletion worker error")
            await asyncio.sleep(1)


def start_background_workers() -> None:
    if not _workers:
        _workers.append(asyncio.create_task(_deletion_worker()))


async def stop_background_workers() -> None:
    for task in _workers:
        task.cancel()
    for task in _workers:
        try:
            await task
        except (asyncio.CancelledError, Exception):
            pass
    _workers.clear()


# --------------------------------------------------------------------------- #
# Settings
# --------------------------------------------------------------------------- #
async def get_settings(chat_id: int) -> dict[str, Any]:
    cached = SETTINGS_CACHE.get(chat_id)
    if cached is not None:
        return cached
    settings = await db.get_settings(chat_id)
    SETTINGS_CACHE[chat_id] = settings
    return settings


async def save_group_settings(chat_id: int, key: str, value: Any) -> None:
    settings = dict(await get_settings(chat_id))
    settings[key] = value
    SETTINGS_CACHE[chat_id] = settings
    await db.update_settings(chat_id, settings)


# --------------------------------------------------------------------------- #
# Access control (one place for bans, maintenance, whitelist, force-sub)
# --------------------------------------------------------------------------- #
async def is_subscribed(client, user_id: int) -> bool:
    if not AUTH_CHANNEL:
        return True
    try:
        member = await client.get_chat_member(AUTH_CHANNEL, int(user_id))
    except UserNotParticipant:
        return False
    except (PeerIdInvalid, ChannelPrivate):
        logger.error("AUTH_CHANNEL is wrong or the bot is not an admin there")
        return True
    except Exception:
        logger.exception("Subscription check failed for %s", user_id)
        return True
    return member.status not in (ChatMemberStatus.BANNED, ChatMemberStatus.LEFT)


async def check_access(
    client, user_id: int, *, require_subscription: bool = True, whitelist_only: bool = False
) -> tuple[bool, str | None]:
    """Returns (allowed, reason) where reason is banned/maintenance/
    not_authorised/subscribe."""
    if not user_id:
        return False, "not_authorised"
    if user_id in ADMINS:
        return True, None
    if user_id in temp.BANNED_USERS:
        return False, "banned"
    if temp.MAINTENANCE_MODE:
        return False, "maintenance"
    if whitelist_only and AUTH_USERS and user_id not in AUTH_USERS:
        return False, "not_authorised"
    if require_subscription and AUTH_CHANNEL and not await is_subscribed(client, user_id):
        return False, "subscribe"
    return True, None


async def is_chat_admin(client, chat_id: int, user_id: int) -> bool:
    if user_id in ADMINS:
        return True
    cache_key = (chat_id, user_id)
    cached = ADMIN_CACHE.get(cache_key)
    if cached is not None:
        return cached
    try:
        member = await client.get_chat_member(chat_id, user_id)
        result = member.status in (ChatMemberStatus.ADMINISTRATOR, ChatMemberStatus.OWNER)
    except Exception:
        result = False
    ADMIN_CACHE[cache_key] = result
    return result


async def bot_can_delete(client, chat_id: int) -> bool:
    cache_key = (chat_id, "bot_delete")
    cached = ADMIN_CACHE.get(cache_key)
    if cached is not None:
        return cached
    try:
        member = await client.get_chat_member(chat_id, "me")
        privileges = getattr(member, "privileges", None)
        result = bool(privileges and getattr(privileges, "can_delete_messages", False))
    except Exception:
        result = False
    ADMIN_CACHE[cache_key] = result
    return result


# --------------------------------------------------------------------------- #
# Users and logging
# --------------------------------------------------------------------------- #
async def add_new_user(client, user) -> None:
    """Persist first; Telegram logging must never block registration."""
    from info import LOG_CHANNEL
    from Script import script

    created = await db.upsert_user(user.id, user.first_name)
    if not created:
        return
    try:
        now = local_now()
        start, end = day_bounds_utc(now)
        await client.send_message(
            LOG_CHANNEL,
            script.LOG_TEXT_P.format(
                user_id=user.id,
                mention=user.mention,
                username=esc(user.username or "none"),
                total=await db.total_users_count(),
                today_count=await db.daily_users_count(start, end),
                date=now.strftime("%d-%m-%Y"),
                time=now.strftime("%I:%M:%S %p"),
            ),
        )
    except Exception:
        logger.exception("New-user log failed for %s", user.id)


# --------------------------------------------------------------------------- #
# Verification
# --------------------------------------------------------------------------- #
async def check_verification(user_id: int) -> bool:
    if not IS_VERIFY:
        return True
    if user_id in ADMINS:
        return True
    return await db.is_verified(user_id)


async def mark_verified(client, user_id: int) -> datetime:
    from info import LOG_CHANNEL

    until = datetime.now(timezone.utc) + timedelta(hours=VERIFY_HOURS)
    await db.set_verified(user_id, until)
    try:
        local = until.astimezone(TZ)
        await client.send_message(
            LOG_CHANNEL,
            f"#Verified\nUser: <code>{user_id}</code>\n"
            f"Valid until: {local.strftime('%d-%m-%Y %I:%M %p')}",
        )
    except Exception:
        logger.exception("Verification log failed")
    return until


async def build_verify_buttons(user_id: int, payload: str | None) -> list[list[InlineKeyboardButton]]:
    token = await create_verify_token(user_id, payload)
    deep_link = f"https://t.me/{temp.U_NAME}?start=vf_{token}"
    short = await shorten_link(deep_link)
    row = [InlineKeyboardButton("✅ Verify", url=short)]
    if HOW_TO_VERIFY:
        row.append(InlineKeyboardButton("❓ How to verify", url=HOW_TO_VERIFY))
    return [row]


async def shorten_link(link: str, second: bool = False) -> str:
    """TLS verification stays ON; unknown hosts are rejected; failures fall back
    to the original link instead of leaking a broken URL."""
    api = VERIFY2_API if second else SHORTLINK_API
    host = (VERIFY2_URL if second else SHORTLINK_URL).strip().lower()
    if not api or not host:
        return link
    host = urlparse(host if "://" in host else f"https://{host}").netloc or host
    if ALLOWED_SHORTENER_HOSTS and host not in ALLOWED_SHORTENER_HOSTS:
        logger.error("Shortener host %s is not in ALLOWED_SHORTENER_HOSTS", host)
        return link

    session = await get_http_session()
    try:
        if host == "api.shareus.in":
            url = f"https://{host}/shortLink"
            params = {"token": api, "format": "json", "link": link}
            key = "shortlink"
        else:
            url = f"https://{host}/api"
            params = {"api": api, "url": link}
            key = "shortenedUrl"
        async with session.get(url, params=params, raise_for_status=True) as response:
            data = await response.json(content_type=None)
        if isinstance(data, dict) and str(data.get("status", "")).lower() == "success":
            return data.get(key) or link
        logger.error("Shortener rejected the request: %s", data)
    except Exception:
        logger.exception("Shortener request failed for host %s", host)
    return link


# --------------------------------------------------------------------------- #
# Spell check
# --------------------------------------------------------------------------- #
async def search_gagala(text: str) -> list[str]:
    session = await get_http_session()
    query = re.sub(r"\s+", "+", normalise_query(text))
    if not query:
        return []
    try:
        async with session.get(
            f"https://www.google.com/search?q={query}", raise_for_status=True
        ) as response:
            html = await response.text()
        soup = BeautifulSoup(html, "html.parser")
        return [tag.get_text() for tag in soup.find_all("h3")][:10]
    except Exception:
        logger.warning("Spell-check lookup failed", exc_info=True)
        return []


# --------------------------------------------------------------------------- #
# Telegram helpers
# --------------------------------------------------------------------------- #
def get_file_id(msg: Message):
    if not msg.media:
        return None
    for message_type in (
        "photo", "animation", "audio", "document", "video", "video_note", "voice", "sticker"
    ):
        obj = getattr(msg, message_type, None)
        if obj:
            setattr(obj, "message_type", message_type)
            return obj
    return None


def extract_user(message: Message) -> tuple[int | str | None, str | None]:
    if message.reply_to_message and message.reply_to_message.from_user:
        user = message.reply_to_message.from_user
        return user.id, user.first_name
    if len(message.command) > 1:
        if (
            message.entities
            and len(message.entities) > 1
            and message.entities[1].type == enums.MessageEntityType.TEXT_MENTION
        ):
            entity = message.entities[1]
            return entity.user.id, entity.user.first_name
        raw = message.command[1]
        try:
            return int(raw), raw
        except ValueError:
            return raw, raw
    if message.from_user:
        return message.from_user.id, message.from_user.first_name
    return None, None


async def iter_channel_messages(client, chat_id: int, first_id: int, last_id: int):
    """Version-safe replacement for client.iter_messages()."""
    first_id, last_id = min(first_id, last_id), max(first_id, last_id)
    for batch_start in range(first_id, last_id + 1, 200):
        ids = list(range(batch_start, min(batch_start + 200, last_id + 1)))
        try:
            messages = await client.get_messages(chat_id, ids)
        except FloodWait as error:
            await asyncio.sleep(error.value)
            messages = await client.get_messages(chat_id, ids)
        except Exception:
            logger.exception("get_messages failed for %s %s", chat_id, ids[:1])
            continue
        for message in messages or []:
            if message and not getattr(message, "empty", False):
                yield message


async def send_file_to_user(client, user_id: int, file: FileDoc, *, protect: bool, caption: str):
    """Direct delivery with one automatic file-reference refresh."""
    try:
        return await client.send_cached_media(
            chat_id=user_id,
            file_id=file.file_id,
            caption=caption,
            protect_content=protect,
        )
    except Exception as error:
        text = str(error).upper()
        recoverable = "FILE_REFERENCE" in text or "FILE_ID_INVALID" in text
        if not recoverable or not file.source_chat_id or not file.source_message_id:
            raise
        source = await client.get_messages(file.source_chat_id, file.source_message_id)
        media = getattr(source, source.media.value, None) if source and source.media else None
        if not media:
            raise
        await refresh_file_id(file.file_unique_id, media.file_id)
        return await client.send_cached_media(
            chat_id=user_id,
            file_id=media.file_id,
            caption=caption,
            protect_content=protect,
        )


def default_caption(file: FileDoc) -> str:
    return format_file_caption(CUSTOM_FILE_CAPTION or "{file_name}", file)