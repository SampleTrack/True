import asyncio
import html
import logging
import os
import platform
import random
import re
import string
import subprocess
import time as _time
from collections import Counter, OrderedDict
from datetime import datetime, timedelta, timezone
from typing import Optional

import aiohttp
from pyrogram import enums
from pyrogram.errors import MediaCaptionTooLong, MessageNotModified, UserNotParticipant
from pyrogram.types import InlineKeyboardButton, InlineKeyboardMarkup

from Script import script
from database.users_chats_db import DEFAULT_BOT_SETTINGS, IST, db, ist_now
from info import (
    ADMINS,
    AUTH_CHANNEL,
    BOT_VERSION,
    CHANNELS,
    CUSTOM_FILE_CAPTION,
    FILE_CHANNEL,
    FILE_FORWARD,
    LOG_CHANNEL,
    SUPPORT_CHAT,
    UPDATE_CHANNEL,
)

logger = logging.getLogger(__name__)
logger.setLevel(logging.INFO)


class TTLCache:
    """Bounded in-memory LRU+TTL cache with hit/miss telemetry (no external deps)."""

    def __init__(self, maxsize: int = 1000, ttl: int = 600):
        self.maxsize = maxsize
        self.ttl = ttl
        self._store = OrderedDict()
        self.hits = 0
        self.misses = 0

    def _evict_expired(self, now: float):
        expired = [k for k, (_, exp) in self._store.items() if exp <= now]
        for k in expired:
            self._store.pop(k, None)

    def get(self, key, default=None):
        item = self._store.get(key)
        if item is None:
            self.misses += 1
            return default
        value, exp = item
        if exp <= _time.monotonic():
            self._store.pop(key, None)
            self.misses += 1
            return default
        self._store.move_to_end(key)
        self.hits += 1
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

    def __len__(self):
        return len(self._store)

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

    def hit_rate(self) -> float:
        total = self.hits + self.misses
        return (self.hits / total * 100.0) if total else 0.0


TOKENS = TTLCache(maxsize=5000, ttl=12 * 3600)
SUB_CACHE = TTLCache(maxsize=5000, ttl=60)
SPELL_CACHE = TTLCache(maxsize=1000, ttl=1800)
INVITE_CACHE = TTLCache(maxsize=10, ttl=1800)
STATS_CACHE = TTLCache(maxsize=5, ttl=300)
FILES_SIZE_CACHE = TTLCache(maxsize=5, ttl=300)
CHAT_ADMIN_CACHE = TTLCache(maxsize=1000, ttl=300)

DEL_INFO_ALERT = (
    "⏳ Auto-delete keeps the channel clean.\n"
    "Please download or save this file before the timer expires!"
)

_MB = 1024 * 1024
_GB = 1024 * _MB

QUALITY_OPTIONS = ("480p", "720p", "1080p", "2160p")
QUALITY_REGEX = {
    "480p": r"(?:^|[^a-zA-Z0-9])480p(?:$|[^0-9])",
    "720p": r"(?:^|[^a-zA-Z0-9])720p(?:$|[^0-9])",
    "1080p": r"(?:^|[^a-zA-Z0-9])1080p(?:$|[^0-9])",
    "2160p": r"(?:^|[^a-zA-Z0-9])(?:2160p(?:$|[^0-9])|(?:4k|uhd)(?:$|[^a-zA-Z0-9]))",
}
SIZE_OPTIONS = (
    ("lt500", "< 500 MB"),
    ("500_1g", "500M–1G"),
    ("1g_2g", "1G–2G"),
    ("gt2g", "2 GB+"),
)
SIZE_RANGES = {
    "lt500": (0, 500 * _MB),
    "500_1g": (500 * _MB, _GB),
    "1g_2g": (_GB, 2 * _GB),
    "gt2g": (2 * _GB, None),
}
LANG_OPTIONS = (
    ("hin", "Hindi"),
    ("eng", "English"),
    ("tam", "Tamil"),
    ("tel", "Telugu"),
    ("mal", "Malayalam"),
    ("kan", "Kannada"),
    ("mar", "Marathi"),
    ("dual", "Dual"),
)
LANG_REGEX = {
    "hin": r"(?:^|[^a-zA-Z0-9])(?:hin(?:$|[^a-zA-Z0-9])|hindi(?:$|[^a-zA-Z0-9]|dub))",
    "eng": r"(?:^|[^a-zA-Z0-9])(?:eng(?:$|[^a-zA-Z0-9])|english(?:$|[^a-zA-Z0-9]|dub))",
    "tam": r"(?:^|[^a-zA-Z0-9])(?:tam(?:$|[^a-zA-Z0-9])|tamil(?:$|[^a-zA-Z0-9]|dub))",
    "tel": r"(?:^|[^a-zA-Z0-9])(?:tel(?:$|[^a-zA-Z0-9])|telugu(?:$|[^a-zA-Z0-9]|dub))",
    "mal": r"(?:^|[^a-zA-Z0-9])(?:mal(?:$|[^a-zA-Z0-9])|malayalam(?:$|[^a-zA-Z0-9]|dub))",
    "kan": r"(?:^|[^a-zA-Z0-9])(?:kan(?:$|[^a-zA-Z0-9])|kannada(?:$|[^a-zA-Z0-9]|dub))",
    "mar": r"(?:^|[^a-zA-Z0-9])(?:mar(?:$|[^a-zA-Z0-9])|marathi(?:$|[^a-zA-Z0-9]|dub))",
    "dual": r"(?:^|[^a-zA-Z0-9])(?:dual|multi)(?:$|[^a-zA-Z0-9]|audio)",
}

_SEARCH_PUNCT_RE = re.compile(r"[_\.\-\+\!\?\,\:\;\(\)\[\]\{\}\/\\\|\~\`\'\"@#$%^&*=]+")
_KEEP_ALPHA_NUM_RE = re.compile(r"^(s\d{1,2}e\d{1,2}|s\d{1,2}|e\d{1,2}|h264|h265|x264|x265|4k|mp4|m4v|\d+p)$", re.IGNORECASE)
_SPLIT_ALPHA_NUM_RE = re.compile(r"([a-zA-Z]{2,})(\d{1,2})$")
_YEAR_RE = re.compile(r"^(19\d{2}|20\d{2})$")
_NOISE_WORDS = frozenset({
    "pls", "plz", "please", "plis", "ples", "send", "snd", "give", "gib", "me",
    "movie", "movies", "film", "films", "new", "latest", "full", "link", "file",
    "find", "download", "chahiye", "bro", "bruh", "sir", "anyone", "any", "with",
    "subtitle", "subtitles", "sub", "pleasee", "hd", "upload", "dedo", "bhejo",
})
_TIME_UNIT_RE = re.compile(r"^(\d+)([mhd])$", re.IGNORECASE)

_http_session: Optional[aiohttp.ClientSession] = None
_SEARCH_COUNTS: Counter = Counter()
_SEARCH_DIRTY = 0


class temp(object):
    BANNED_USERS = set()
    BANNED_CHATS = set()
    ME = None
    U_NAME = None
    B_NAME = None
    STARTED_AT = _time.monotonic()
    DEPLOY_INFO = None
    USERS_CANCEL = False
    GROUPS_CANCEL = False
    VERIFY = TTLCache(maxsize=5000, ttl=12 * 3600)
    BOT_SETTINGS = dict(DEFAULT_BOT_SETTINGS)


def _parse_repo_slug(remote_url: str) -> str:
    url = (remote_url or "").strip()
    if not url:
        return ""
    url = re.sub(r"\.git$", "", url)
    m = re.search(r"github\.com[:/]([^/]+/[^/]+)$", url, re.IGNORECASE)
    return m.group(1) if m else url


def get_deploy_info() -> dict:
    """Return cached {repo, branch, commit} from Render env vars or local git."""
    if temp.DEPLOY_INFO is not None:
        return temp.DEPLOY_INFO

    repo = os.environ.get("RENDER_GIT_REPO_SLUG", "").strip()
    branch = os.environ.get("RENDER_GIT_BRANCH", "").strip()
    commit = os.environ.get("RENDER_GIT_COMMIT", "").strip()

    for key, cmd in (
        ("repo", ["git", "config", "--get", "remote.origin.url"]),
        ("branch", ["git", "rev-parse", "--abbrev-ref", "HEAD"]),
        ("commit", ["git", "rev-parse", "--short", "HEAD"]),
    ):
        val = {"repo": repo, "branch": branch, "commit": commit}[key]
        if not val:
            try:
                out = subprocess.check_output(cmd, stderr=subprocess.DEVNULL, timeout=2, text=True).strip()
                if key == "repo":
                    repo = _parse_repo_slug(out)
                elif key == "branch":
                    branch = out
                else:
                    commit = out
            except Exception:
                pass

    info = {
        "repo": repo or "Unknown",
        "branch": branch or "Unknown",
        "commit": commit[:7] if commit else "Unknown",
    }
    temp.DEPLOY_INFO = info
    return info


def normalize_search_query(text: str) -> str:
    """Normalize punctuation while preserving Unicode letters and numbers."""
    cleaned = _SEARCH_PUNCT_RE.sub(" ", (text or "").lower())
    return " ".join(cleaned.split())


def parse_search_query(raw_text: str) -> dict:
    """Clean filler words, split glued title+number tokens (e.g. kgf2 -> kgf 2), and extract hints."""
    norm = normalize_search_query(raw_text)
    raw_tokens = norm.split()
    if not raw_tokens:
        return {"query": "", "words": [], "core_words": [], "year": None, "quality": None, "lang": None}

    expanded = []
    for tok in raw_tokens:
        if _KEEP_ALPHA_NUM_RE.match(tok):
            expanded.append(tok)
            continue
        m = _SPLIT_ALPHA_NUM_RE.match(tok)
        if m:
            expanded.extend([m.group(1), m.group(2)])
        else:
            expanded.append(tok)

    # Strip noise words only if meaningful words remain
    meaningful = [w for w in expanded if w not in _NOISE_WORDS]
    words = meaningful if meaningful else expanded

    year = None
    quality = None
    lang = None
    core_words = []
    for w in words:
        if _YEAR_RE.match(w) and year is None:
            year = w
        elif w in ("480p", "720p", "1080p", "2160p", "4k"):
            quality = "2160p" if w == "4k" else w
        elif w in ("hindi", "hin"):
            lang = "hin"
        elif w in ("english", "eng"):
            lang = "eng"
        elif w in ("tamil", "tam"):
            lang = "tam"
        elif w in ("telugu", "tel"):
            lang = "tel"
        elif w in ("malayalam", "mal"):
            lang = "mal"
        elif w in ("kannada", "kan"):
            lang = "kan"
        elif w in ("marathi", "mar"):
            lang = "mar"
        elif w in ("dual", "multi"):
            lang = "dual"
        else:
            core_words.append(w)

    return {
        "query": " ".join(words),
        "words": words,
        "core_words": core_words if core_words else words,
        "year": year,
        "quality": quality,
        "lang": lang,
    }


def record_search_term(query: str):
    """Track popular search queries in RAM and flush periodically to MongoDB."""
    global _SEARCH_DIRTY
    clean = normalize_search_query(query)
    if not clean or len(clean) < 3 or len(clean) > 60:
        return
    _SEARCH_COUNTS[clean] += 1
    _SEARCH_DIRTY += 1
    if len(_SEARCH_COUNTS) > 250:
        top = dict(_SEARCH_COUNTS.most_common(120))
        _SEARCH_COUNTS.clear()
        _SEARCH_COUNTS.update(top)
    if _SEARCH_DIRTY >= 25:
        _SEARCH_DIRTY = 0
        try:
            loop = asyncio.get_running_loop()
            loop.create_task(db.save_search_analytics(dict(_SEARCH_COUNTS.most_common(100))))
        except RuntimeError:
            pass


async def load_search_analytics():
    """Warm top-search counter from MongoDB on startup."""
    saved = await db.get_search_analytics()
    for term, cnt in saved.items():
        if isinstance(cnt, (int, float)) and cnt > 0:
            _SEARCH_COUNTS[str(term)] += int(cnt)


def get_top_search_terms(limit: int = 10) -> list:
    return _SEARCH_COUNTS.most_common(limit)


def format_media_caption(title: str, size: str, raw_caption: Optional[str] = None) -> str:
    """Format custom or default file caption safely capped at Telegram's 1024-char limit."""
    cap = raw_caption
    if CUSTOM_FILE_CAPTION:
        try:
            cap = CUSTOM_FILE_CAPTION.format(
                file_name='' if title is None else title,
                file_size='' if size is None else size,
                file_caption='' if raw_caption is None else raw_caption,
            )
        except Exception as e:
            logger.exception(e)
    if not cap:
        cap = f"{title}"
    return str(cap)[:1024]


_LANG_SHORT = {
    "hin": "Hin",
    "eng": "Eng",
    "tam": "Tam",
    "tel": "Tel",
    "mal": "Mal",
    "kan": "Kan",
    "mar": "Mar",
    "dual": "Dual",
}
COMPILED_QUALITY_RES = {k: re.compile(v, re.IGNORECASE) for k, v in QUALITY_REGEX.items()}
COMPILED_LANG_RES = {k: re.compile(v, re.IGNORECASE) for k, v in LANG_REGEX.items()}
_COMPILED_QUALITY_RES = COMPILED_QUALITY_RES
_COMPILED_LANG_RES = COMPILED_LANG_RES
_LANG_MAP = dict(LANG_OPTIONS)
_SIZE_MAP = dict(SIZE_OPTIONS)


def extract_media_badges(file_name: Optional[str], file_type: Optional[str] = None) -> dict:
    """Extract readable quality, language, and extension badges from a title."""
    raw = str(file_name or "")
    quality = None
    for q_key in ("2160p", "1080p", "720p", "480p"):
        if COMPILED_QUALITY_RES[q_key].search(raw):
            quality = "4K" if q_key == "2160p" else q_key
            break

    lang_code = None
    lang_full = None
    lang_short = None
    for code, label in LANG_OPTIONS:
        if COMPILED_LANG_RES[code].search(raw):
            lang_code = code
            lang_full = label
            lang_short = _LANG_SHORT.get(code, label[:3])
            break

    ext_match = re.search(r"\b(mkv|mp4|avi|webm|mov|m4v|mp3|flac|aac|m4a)\b", raw, re.IGNORECASE)
    ext = ext_match.group(1).upper() if ext_match else (file_type.upper() if file_type else "FILE")
    return {
        "quality": quality,
        "lang": lang_short,
        "lang_full": lang_full,
        "lang_code": lang_code,
        "ext": ext,
    }


def format_tag_first_button_label(
    file_name: Optional[str],
    file_size: int,
    file_type: Optional[str] = None,
    max_len: int = 58,
) -> str:
    """Option B tag-first label so Size, Quality & Language never truncate on mobile."""
    badges = extract_media_badges(file_name, file_type)
    tag_parts = [get_size(file_size or 0)]
    if badges["quality"]:
        tag_parts.append(badges["quality"])
    if badges["lang"]:
        tag_parts.append(badges["lang"])
    prefix = f"[{' · '.join(tag_parts)}] "

    title = " ".join(str(file_name or "Untitled").split())
    avail = max(12, max_len - len(prefix))
    if len(title) > avail:
        title = title[: avail - 1].rstrip() + "…"
    return f"{prefix}{title}"


def generate_file_buttons(files, pre: str, single_button: bool):
    """Shared Option B tag-first inline keyboard builder for PM, Group & Recent lists."""
    if single_button:
        return [
            [
                InlineKeyboardButton(
                    text=format_tag_first_button_label(
                        f.file_name,
                        getattr(f, "file_size", 0),
                        getattr(f, "file_type", None),
                    ),
                    callback_data=f"{pre}#{f.file_id}",
                )
            ]
            for f in files
        ]
    rows = []
    for f in files:
        badges = extract_media_badges(f.file_name, getattr(f, "file_type", None))
        tags = [t for t in (badges["quality"], badges["lang"]) if t]
        title = " ".join(str(f.file_name or "Untitled").split())
        label = f"[{' · '.join(tags)}] {title}" if tags else title
        rows.append([
            InlineKeyboardButton(text=label[:44], callback_data=f"{pre}#{f.file_id}"),
            InlineKeyboardButton(text=get_size(getattr(f, "file_size", 0)), callback_data=f"{pre}#{f.file_id}"),
        ])
    return rows


def format_search_caption(
    query_text: str,
    total: int,
    quality: Optional[str] = None,
    lang: Optional[str] = None,
    size: Optional[str] = None,
) -> str:
    """Unified clean HTML search summary card shared by Group and PM filters."""
    tags = []
    if quality:
        tags.append("4K" if quality == "2160p" else quality.upper())
    if size:
        tags.append(_SIZE_MAP.get(size, size))
    if lang:
        tags.append(_LANG_MAP.get(lang, lang.upper()))
    tag_str = f" · <code>{' · '.join(tags)}</code>" if tags else ""
    return (
        "<b>🔍 Search Results</b>\n"
        f"<blockquote><b>Query:</b> <code>{html.escape(str(query_text))}</code>{tag_str}\n"
        f"<b>Matches:</b> <code>{total:,}</code> files</blockquote>\n"
        "<i>Tap any file below to open it in our channel:</i>"
    )


def build_filter_rows(
    key: str,
    quality: Optional[str] = None,
    lang: Optional[str] = None,
    menu: Optional[str] = None,
    size: Optional[str] = None,
):
    """Build sleek collapsible Quality / Size / Language filter chip rows for search menus."""
    q_label = f"🎞 {('4K' if quality == '2160p' else quality)} ✓" if quality else "🎞 Quality"
    s_label = f"💾 {_SIZE_MAP.get(size, size)} ✓" if size else "💾 Size"
    l_name = _LANG_MAP.get(lang, lang) if lang else None
    l_label = f"🌐 {l_name} ✓" if l_name else "🌐 Language"

    rows = [[
        InlineKeyboardButton(q_label, callback_data=f"fmenu#q#{key}"),
        InlineKeyboardButton(s_label, callback_data=f"fmenu#s#{key}"),
        InlineKeyboardButton(l_label, callback_data=f"fmenu#l#{key}"),
    ]]

    if menu == "q":
        rows.append([
            InlineKeyboardButton(f"{'• ' if quality == q else ''}{'4K' if q == '2160p' else q.upper()}", callback_data=f"fset#q:{q}#{key}")
            for q in QUALITY_OPTIONS
        ])
    elif menu == "s":
        rows.append([
            InlineKeyboardButton(f"{'• ' if size == code else ''}{label}", callback_data=f"fset#s:{code}#{key}")
            for code, label in SIZE_OPTIONS
        ])
    elif menu == "l":
        lang_btns = [
            InlineKeyboardButton(f"{'• ' if lang == code else ''}{label}", callback_data=f"fset#l:{code}#{key}")
            for code, label in LANG_OPTIONS
        ]
        rows.append(lang_btns[:4])
        rows.append(lang_btns[4:8])
    return rows


def build_search_markup(
    files,
    key: str,
    req: int,
    offset: int,
    n_offset,
    total: int,
    next_prefix: str = "next",
    file_prefix: str = "file",
    quality: Optional[str] = None,
    lang: Optional[str] = None,
    menu: Optional[str] = None,
    pages_cb: str = "pages",
    size: Optional[str] = None,
) -> InlineKeyboardMarkup:
    """Shared Group/PM search keyboard with Option B tag-first buttons, pagination, filters, and Close."""
    btn = generate_file_buttons(files, file_prefix, bool(get_bot_setting('SINGLE_BUTTON', True)))
    total_pages = max(1, (int(total) + 9) // 10)
    current_page = (offset // 10) + 1
    if total_pages > 1 or offset > 0:
        nav_row = []
        if offset > 0:
            nav_row.append(InlineKeyboardButton("‹ Prev", callback_data=f"{next_prefix}_{req}_{key}_{max(0, offset - 10)}"))
        nav_row.append(InlineKeyboardButton(f"{current_page} / {total_pages}", callback_data=pages_cb))
        if str(n_offset).isdigit() and int(n_offset) > 0:
            nav_row.append(InlineKeyboardButton("Next ›", callback_data=f"{next_prefix}_{req}_{key}_{n_offset}"))
        btn.append(nav_row)
    btn.extend(build_filter_rows(key, quality=quality, lang=lang, menu=menu, size=size))
    footer = []
    if quality or size or lang:
        footer.append(InlineKeyboardButton("🔄 Reset Filters", callback_data=f"fset#clear#{key}"))
    footer.append(InlineKeyboardButton("✕ Close", callback_data="close_data"))
    btn.append(footer)
    return InlineKeyboardMarkup(btn)


def build_delivery_notice_markup(channel_link: str) -> InlineKeyboardMarkup:
    """Consistent delivery notice keyboard pointing strictly to FILE_CHANNEL post."""
    rows = [[InlineKeyboardButton("📂 Open File in Channel", url=channel_link)]]
    footer = []
    if FILE_FORWARD:
        footer.append(InlineKeyboardButton("📢 File Channel", url=FILE_FORWARD))
    footer.append(InlineKeyboardButton("✕ Close", callback_data="close_data"))
    rows.append(footer)
    return InlineKeyboardMarkup(rows)


def build_force_sub_markup(invite_link: str, claim_cb: str) -> InlineKeyboardMarkup:
    """Conversion-focused Force-Sub prompt keyboard."""
    return InlineKeyboardMarkup([
        [InlineKeyboardButton("📢 Join Updates Channel", url=invite_link)],
        [
            InlineKeyboardButton("✅ Claim Access", callback_data=claim_cb),
            InlineKeyboardButton("✕ Close", callback_data="close_data"),
        ],
    ])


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


def get_pm_clean_delay() -> int:
    """Return PM auto-clean delay in seconds based on DELETE_DELAY_MIN setting."""
    return max(1, int(get_bot_setting('DELETE_DELAY_MIN', 10) or 10)) * 60


def schedule_pm_auto_clean(message, *bot_replies, delay: Optional[int] = None):
    """Auto-delete non-admin PM messages and bot replies after delay (leaves /start untouched)."""
    if not message or not getattr(message, "chat", None):
        return
    if message.chat.type != enums.ChatType.PRIVATE:
        return
    user = getattr(message, "from_user", None)
    if user and user.id in ADMINS:
        return
    cmd = getattr(message, "command", None)
    if cmd and str(cmd[0]).lower() == "start":
        return

    wait_sec = delay if delay is not None else get_pm_clean_delay()
    asyncio.create_task(safe_delete(message, wait_sec))
    for rep in bot_replies:
        if rep is not None:
            asyncio.create_task(safe_delete(rep, wait_sec))


def schedule_pm_reply_clean(chat, user_id: Optional[int], *bot_replies, delay: Optional[int] = None):
    """Auto-delete bot-sent PM follow-up replies for non-admins."""
    if not chat or chat.type != enums.ChatType.PRIVATE:
        return
    if user_id and user_id in ADMINS:
        return
    wait_sec = delay if delay is not None else get_pm_clean_delay()
    for rep in bot_replies:
        if rep is not None:
            asyncio.create_task(safe_delete(rep, wait_sec))


_HTML_TAG_RE = re.compile(r"<[^>]+>")


def _visible_utf16_len(text: str) -> int:
    """Estimate Telegram's visible caption/message length in UTF-16 code units."""
    plain = html.unescape(_HTML_TAG_RE.sub("", text or ""))
    return len(plain.encode("utf-16-le")) // 2


async def safe_edit_or_replace(
    message,
    text: str,
    reply_markup=None,
    parse_mode=enums.ParseMode.HTML,
    disable_web_page_preview: bool = True,
):
    """Edit message text, or replace media messages with a text message when >1024 caption limit."""
    if message is None:
        return None
    is_media = bool(getattr(message, "media", None))
    if is_media and _visible_utf16_len(text) > 1000:
        new_msg = await message._client.send_message(
            chat_id=message.chat.id,
            text=text,
            reply_markup=reply_markup,
            parse_mode=parse_mode,
            disable_web_page_preview=disable_web_page_preview,
        )
        await safe_delete(message)
        return new_msg
    try:
        return await message.edit_text(
            text=text,
            reply_markup=reply_markup,
            parse_mode=parse_mode,
            disable_web_page_preview=disable_web_page_preview,
        )
    except MessageNotModified:
        return message
    except MediaCaptionTooLong:
        new_msg = await message._client.send_message(
            chat_id=message.chat.id,
            text=text,
            reply_markup=reply_markup,
            parse_mode=parse_mode,
            disable_web_page_preview=disable_web_page_preview,
        )
        await safe_delete(message)
        return new_msg


async def deliver_to_file_channel(
    client,
    file_id: str,
    title: str,
    size: str,
    user_mention: str,
    source_name: str,
    protect_content: bool = False,
):
    """Hard guardrail: send indexed media ONLY to FILE_CHANNEL (never to bot PM)."""
    if not FILE_CHANNEL:
        return None
    delay_min = max(1, int(get_bot_setting('DELETE_DELAY_MIN', 10) or 10))
    safe_title = html.escape(str(title or "File"))
    safe_source = html.escape(str(source_name or temp.B_NAME or "Bot"))
    file_cap = script.CHANNEL_CAP.format(
        title=safe_title,
        size=size,
        mention=user_mention,
        delay=delay_min,
        source=safe_source,
    )[:1024]
    ch_buttons = []
    if UPDATE_CHANNEL:
        ch_buttons.append(InlineKeyboardButton("📢 Updates Channel", url=UPDATE_CHANNEL))
    ch_buttons.append(InlineKeyboardButton("⏳ Auto-Delete Info", callback_data="delinfo"))
    file_send = await client.send_cached_media(
        chat_id=FILE_CHANNEL,
        file_id=file_id,
        caption=file_cap,
        protect_content=protect_content,
        parse_mode=enums.ParseMode.HTML,
        reply_markup=InlineKeyboardMarkup([ch_buttons]),
    )
    if get_bot_setting('AUTO_DELETE', False):
        asyncio.create_task(safe_delete(file_send, delay_min * 60))
    return file_send


async def _ensure_user_doc(user):
    if not await db.is_user_exist(user.id):
        await db.add_user(user.id, user.first_name or "User")


async def add_new_user(client, user):
    now = ist_now()
    today = now.date()
    time_str = now.strftime('%I:%M:%S %p')
    await db.add_user(user.id, user.first_name or "User")
    STATS_CACHE.clear()
    total_users = await db.total_users_count()
    daily_users = await db.daily_users_count(today)
    username = f"@{user.username}" if user.username else "N/A"
    if not LOG_CHANNEL:
        return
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
            parse_mode=enums.ParseMode.HTML,
        )
    except Exception as e:
        logger.warning(f"Failed to send new user log: {e}")


async def get_force_sub_link(client) -> Optional[str]:
    """Return a cached invite link for AUTH_CHANNEL to prevent minting links on every /start."""
    if not AUTH_CHANNEL:
        return None
    cached = INVITE_CACHE.get(AUTH_CHANNEL)
    if cached:
        return cached
    channel_id = int(AUTH_CHANNEL) if str(AUTH_CHANNEL).replace("-", "").isdigit() else AUTH_CHANNEL
    invite_obj = await client.create_chat_invite_link(channel_id)
    link = invite_obj.invite_link
    if link:
        INVITE_CACHE[AUTH_CHANNEL] = link
    return link


async def is_subscribed(bot, query, force_refresh: bool = False):
    if not AUTH_CHANNEL:
        return True
    if not getattr(query, "from_user", None):
        return False
    uid = query.from_user.id
    if not force_refresh:
        cached = SUB_CACHE.get(uid)
        if cached is not None:
            return cached
    try:
        user = await bot.get_chat_member(AUTH_CHANNEL, uid)
    except UserNotParticipant:
        SUB_CACHE.pop(uid, None)
        return False
    except Exception as e:
        logger.warning(f"Error checking subscription: {e}")
        return False
    result = user.status != enums.ChatMemberStatus.BANNED
    if result:
        SUB_CACHE[uid] = True
    else:
        SUB_CACHE.pop(uid, None)
    return result


async def get_spell_suggestions(raw_text: str):
    """Fast, zero-network local DB fuzzy spelling suggestions (replaces Google scraping)."""
    parsed = parse_search_query(raw_text)
    query = parsed["query"]
    if not query or len(query) < 2:
        return []
    cached = SPELL_CACHE.get(query)
    if cached is not None:
        return cached
    from database.ia_filterdb import get_local_spell_suggestions
    suggestions = await get_local_spell_suggestions(query)
    SPELL_CACHE[query] = suggestions
    return suggestions


def get_size(size):
    """Get size in readable format."""
    units = ["Bytes", "KB", "MB", "GB", "TB", "PB", "EB"]
    size = float(size)
    i = 0
    while size >= 1024.0 and i < len(units) - 1:
        i += 1
        size /= 1024.0
    return "%.2f %s" % (size, units[i])


def get_ram_usage_mb() -> float:
    """Read current process RSS memory in MB (Linux /proc fallback safe)."""
    try:
        with open("/proc/self/status", "r", encoding="utf-8") as f:
            for line in f:
                if line.startswith("VmRSS:"):
                    kb = int(line.split()[1])
                    return kb / 1024.0
    except Exception:
        pass
    try:
        import resource
        return resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / 1024.0
    except Exception:
        return 0.0


async def send_verification_log(bot, user, date_temp, time_temp):
    if not LOG_CHANNEL:
        return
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
    TOKENS[(user.id, token)] = True
    expiry = ist_now() + timedelta(hours=12)
    await update_verify_status(bot, user, expiry.strftime("%Y-%m-%d"), expiry.strftime("%H:%M:%S"))


async def check_token(bot, user, token):
    if isinstance(user, int):
        user = await bot.get_users(user)
    await _ensure_user_doc(user)
    key = (user.id, token)
    ram_state = TOKENS.get(key)
    if ram_state is False:
        TOKENS[key] = True
        await db.consume_pending_token(user.id, token)
        return True
    if ram_state is True:
        return False
    if await db.consume_pending_token(user.id, token):
        TOKENS[key] = True
        return True
    return False


async def get_verify_shorted_link(num, link):
    from info import SHORTLINK_API, SHORTLINK_URL, VERIFY2_API, VERIFY2_URL
    api_key = SHORTLINK_API if int(num) == 1 else VERIFY2_API
    domain = SHORTLINK_URL if int(num) == 1 else VERIFY2_URL

    if link.startswith("http://"):
        link = "https://" + link[7:]

    if not api_key or not domain:
        logger.error("Shortlink API key or domain is not configured.")
        return None

    session = await get_http_session()
    if domain == "api.shareus.in":
        url = f"https://{domain}/shortLink"
        params = {"token": api_key, "format": "json", "link": link}
        field = "shortlink"
    else:
        url = f"https://{domain}/api"
        params = {'api': api_key, 'url': link}
        field = "shortenedUrl"

    try:
        async with session.get(url, params=params, raise_for_status=True) as response:
            data = await response.json(content_type=None)
            if data.get("status") == "success" and data.get(field):
                return data[field]
            logger.error(f"Shortlink error ({domain}): {data.get('message')}")
            return None
    except Exception as e:
        logger.error(f"Shortlink request failed ({domain}): {e}")
        return None


def _parse_verify_datetime(status) -> datetime:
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
    TOKENS[(user.id, token)] = False
    await db.save_pending_token(user.id, token)
    url = f"{link}verify-{user.id}-{token}-{fileid}"
    status = await get_verify_status(user.id)
    last_verified_date = (_parse_verify_datetime(status) - timedelta(hours=12)).date()
    vr_num = 2 if last_verified_date == ist_now().date() else 1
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
    return _parse_verify_datetime(status) >= ist_now()


async def build_live_stats_text(force_refresh: bool = False) -> str:
    """Shared cached /stats formatter for both /stats command and admin_stats callback."""
    if not force_refresh:
        cached = STATS_CACHE.get("stats_text")
        if cached:
            return cached

    from database.ia_filterdb import Media, get_total_files_size

    today = ist_now().date()
    (
        total_users, banned_users, today_users, bot_status,
        total_chats, disabled_chats, today_chats,
        files, files_size, db_stats,
    ) = await asyncio.gather(
        db.total_users_count(),
        db.col.count_documents({'ban_status.is_banned': True}),
        db.daily_users_count(today),
        db.get_bot_status(),
        db.total_chat_count(),
        db.grp.count_documents({'chat_status.is_disabled': True}),
        db.daily_chats_count(today),
        Media.collection.count_documents({}),
        get_total_files_size(),
        db.get_db_stats(),
    )
    disk_used = db_stats['total_size']
    free = max(0, 536870912 - disk_used)
    text = script.STATUS_TXT.format(
        files=files,
        files_size=get_size(files_size),
        users=total_users,
        banned=banned_users,
        today_users=today_users,
        active_users=bot_status['daily_active_users'],
        chats=total_chats,
        disabled=disabled_chats,
        today_chats=today_chats,
        data_size=get_size(db_stats['data_size']),
        index_size=get_size(db_stats['index_size']),
        disk_used=get_size(disk_used),
        free_size=get_size(free),
    )
    STATS_CACHE["stats_text"] = text
    return text


async def build_admin_info_text() -> str:
    """Diagnostic health card showing RAM, cache hit rates, uptime, DB size, and deploy info."""
    from database.ia_filterdb import FILE_CACHE, POOL_CACHE, SEARCH_CACHE

    deploy = get_deploy_info()
    uptime_s = int(max(0.0, _time.monotonic() - temp.STARTED_AT))
    d, rem = divmod(uptime_s, 86400)
    h, rem = divmod(rem, 3600)
    m, s = divmod(rem, 60)
    db_stats = await db.get_db_stats()
    ram_mb = get_ram_usage_mb()
    disk_pct = (db_stats['total_size'] / 536870912) * 100.0

    return (
        "<b>🩺 System Health</b>\n\n"
        "<blockquote><b>📦 Runtime &amp; Deploy</b>\n"
        f"• <b>Version:</b> <code>v{BOT_VERSION}</code> · <b>Python:</b> <code>{platform.python_version()}</code>\n"
        f"• <b>Repo:</b> <code>{html.escape(deploy['repo'])}</code> (<code>{html.escape(deploy['branch'])}</code>)\n"
        f"• <b>Commit:</b> <code>{html.escape(deploy['commit'])}</code>\n"
        f"• <b>Uptime:</b> <code>{d}d {h}h {m}m {s}s</code> · <b>RAM:</b> <code>{ram_mb:.1f} MB</code></blockquote>\n\n"
        "<blockquote><b>⚡ Cache Hit Rates</b>\n"
        f"• <b>Search:</b> <code>{len(SEARCH_CACHE)}/{SEARCH_CACHE.maxsize}</code> (<code>{SEARCH_CACHE.hit_rate():.1f}%</code>)\n"
        f"• <b>Pools:</b> <code>{len(POOL_CACHE)}/{POOL_CACHE.maxsize}</code> (<code>{POOL_CACHE.hit_rate():.1f}%</code>)\n"
        f"• <b>File:</b> <code>{len(FILE_CACHE)}/{FILE_CACHE.maxsize}</code> (<code>{FILE_CACHE.hit_rate():.1f}%</code>)\n"
        f"• <b>Sub / Admin:</b> <code>{SUB_CACHE.hit_rate():.1f}%</code> / <code>{CHAT_ADMIN_CACHE.hit_rate():.1f}%</code></blockquote>\n\n"
        "<blockquote><b>💾 Atlas M0 Storage</b>\n"
        f"• <b>Used:</b> <code>{get_size(db_stats['total_size'])}</code> / <code>512.00 MB</code> (<code>{disk_pct:.1f}%</code>)\n"
        f"• <b>Tracked Terms:</b> <code>{len(_SEARCH_COUNTS)}</code></blockquote>"
    )


def build_home_screen(user):
    """Return balanced 2-column home text and keyboards for admins vs normal users."""
    add_group_url = f"https://t.me/{temp.U_NAME}?startgroup=true"
    if user and user.id in ADMINS:
        deploy = get_deploy_info()
        text = script.ADMIN_START_TXT.format(
            mention=user.mention,
            username=temp.U_NAME,
            bot_name=temp.B_NAME,
            version=BOT_VERSION,
            repo=html.escape(deploy["repo"]),
            branch=html.escape(deploy["branch"]),
            commit=html.escape(deploy["commit"]),
        )
        buttons = [
            [
                InlineKeyboardButton("📊 Live Stats", callback_data="admin_stats"),
                InlineKeyboardButton("⚙️ Bot Settings", callback_data="admin_settings"),
            ],
            [
                InlineKeyboardButton("🩺 System Health", callback_data="admin_info"),
                InlineKeyboardButton("🛠 Commands", callback_data="admin_cmds"),
            ],
            [
                InlineKeyboardButton("🆕 Recent Files", callback_data="user_recent"),
                InlineKeyboardButton("🔥 Top Searches", callback_data="user_top"),
            ],
            [
                InlineKeyboardButton("📖 User Guide", callback_data="help"),
                InlineKeyboardButton("ℹ️ About", callback_data="about"),
            ],
            [InlineKeyboardButton("＋ Add Bot to Group", url=add_group_url)],
        ]
        return text, InlineKeyboardMarkup(buttons)

    mention = user.mention if user else "User"
    text = script.START_TXT.format(mention, temp.U_NAME, temp.B_NAME)
    row3 = [InlineKeyboardButton("🔐 Access Pass", callback_data="user_verify_status")]
    if SUPPORT_CHAT:
        row3.append(InlineKeyboardButton("💬 Support", url=SUPPORT_CHAT))
    row4 = []
    if UPDATE_CHANNEL:
        row4.append(InlineKeyboardButton("📢 Updates Channel", url=UPDATE_CHANNEL))
    row4.append(InlineKeyboardButton("＋ Add to Group", url=add_group_url))

    buttons = [
        [
            InlineKeyboardButton("🆕 Recent Files", callback_data="user_recent"),
            InlineKeyboardButton("🔥 Top Searches", callback_data="user_top"),
        ],
        [
            InlineKeyboardButton("📖 User Guide", callback_data="help"),
            InlineKeyboardButton("ℹ️ About", callback_data="about"),
        ],
        row3,
        row4,
    ]
    return text, InlineKeyboardMarkup(buttons)


def get_bot_setting(key: str, default=None):
    upper_key = str(key).upper()
    if upper_key in temp.BOT_SETTINGS:
        return temp.BOT_SETTINGS[upper_key]
    return DEFAULT_BOT_SETTINGS.get(upper_key, default)


async def refresh_bot_settings() -> dict:
    temp.BOT_SETTINGS = await db.get_bot_settings()
    return temp.BOT_SETTINGS


async def set_bot_setting(key: str, value):
    upper_key = str(key).upper()
    temp.BOT_SETTINGS[upper_key] = value
    await db.update_bot_setting(upper_key, value)


def is_maintenance_active(user_id: Optional[int] = None) -> bool:
    if not get_bot_setting('MAINTENANCE_MODE', False):
        return False
    if user_id and user_id in ADMINS:
        return False
    return True


SETTINGS_TABS = (
    ("search", "Search"),
    ("delivery", "Delivery"),
    ("access", "Access"),
    ("system", "System"),
)

_SETTING_TAB_MAP = {
    "PM_FILTER_ON": "search",
    "INLINE_PUBLIC": "search",
    "USE_CAPTION_FILTER": "search",
    "SPELL_CHECK_REPLY": "search",
    "SINGLE_BUTTON": "search",
    "P_TTI_SHOW_OFF": "delivery",
    "PROTECT_CONTENT": "delivery",
    "AUTO_DELETE": "delivery",
    "GROUP_AUTO_CLEAN": "delivery",
    "DELETE_DELAY_MIN": "delivery",
    "IS_VERIFY": "access",
    "AUTO_PROMO": "access",
    "NEW_FILE_NOTIFY": "access",
    "PROMO_INTERVAL_HOURS": "access",
    "NOTIFY_LIMITS": "access",
    "MAINTENANCE_MODE": "system",
}


def get_setting_tab(key: str) -> str:
    return _SETTING_TAB_MAP.get(str(key).upper(), "search")


def build_admin_settings_text(category: str = "search") -> str:
    cat = category if category in ("search", "delivery", "access", "system") else "search"

    def _onoff(k):
        return "ON" if get_bot_setting(k, False) else "OFF"

    if cat == "delivery":
        body = (
            f"• <b>Delivery Path (<code>P_TTI_SHOW_OFF</code>):</b> <code>{'PM Link → Channel' if get_bot_setting('P_TTI_SHOW_OFF', False) else 'Direct Channel'}</code>\n"
            f"• <b>Forward Protection (<code>PROTECT_CONTENT</code>):</b> <code>{_onoff('PROTECT_CONTENT')}</code>\n"
            f"• <b>Auto-Delete Files (<code>AUTO_DELETE</code>):</b> <code>{_onoff('AUTO_DELETE')}</code>\n"
            f"• <b>Group Auto-Clean (<code>GROUP_AUTO_CLEAN</code>):</b> <code>{_onoff('GROUP_AUTO_CLEAN')}</code>\n"
            f"• <b>Auto-Delete Timer (<code>DELETE_DELAY_MIN</code>):</b> <code>{get_bot_setting('DELETE_DELAY_MIN', 10)} min</code>"
        )
        tab_title = "Delivery &amp; Cleanup"
    elif cat == "access":
        body = (
            f"• <b>User Verification (<code>IS_VERIFY</code>):</b> <code>{_onoff('IS_VERIFY')}</code>\n"
            f"• <b>Auto Group Promo (<code>AUTO_PROMO</code>):</b> <code>{_onoff('AUTO_PROMO')}</code>\n"
            f"• <b>New File Alerts (<code>NEW_FILE_NOTIFY</code>):</b> <code>{_onoff('NEW_FILE_NOTIFY')}</code>\n"
            f"• <b>Promo Interval (<code>PROMO_INTERVAL_HOURS</code>):</b> <code>{get_bot_setting('PROMO_INTERVAL_HOURS', 4)}h</code>\n"
            f"• <b>Notify Batch (<code>NOTIFY_LIMITS</code>):</b> <code>U:{get_bot_setting('NOTIFY_USERS_LIMIT', 5)} · G:{get_bot_setting('NOTIFY_GROUPS_LIMIT', 3)}</code>"
        )
        tab_title = "Access &amp; Growth"
    elif cat == "system":
        body = (
            f"• <b>Maintenance Lock (<code>MAINTENANCE_MODE</code>):</b> <code>{_onoff('MAINTENANCE_MODE')}</code>\n"
            f"• <b>Indexed Channels:</b> <code>{len(CHANNELS)}</code>\n"
            f"• <b>Bot Release:</b> <code>v{BOT_VERSION}</code>"
        )
        tab_title = "System Controls"
    else:
        inline_mode = "Public" if get_bot_setting('INLINE_PUBLIC', True) else "Admins Only"
        body = (
            f"• <b>PM Search (<code>PM_FILTER_ON</code>):</b> <code>{_onoff('PM_FILTER_ON')}</code>\n"
            f"• <b>Inline Mode (<code>INLINE_PUBLIC</code>):</b> <code>{inline_mode}</code>\n"
            f"• <b>Caption Filter (<code>USE_CAPTION_FILTER</code>):</b> <code>{_onoff('USE_CAPTION_FILTER')}</code>\n"
            f"• <b>Spell Suggestions (<code>SPELL_CHECK_REPLY</code>):</b> <code>{_onoff('SPELL_CHECK_REPLY')}</code>\n"
            f"• <b>Single Button Style (<code>SINGLE_BUTTON</code>):</b> <code>{_onoff('SINGLE_BUTTON')}</code>"
        )
        tab_title = "Search &amp; Filters"

    return (
        f"<b>⚙️ Bot Settings · {tab_title}</b>\n\n"
        f"<blockquote>{body}</blockquote>\n\n"
        "<i>Switch tabs or tap any control below to update live (saved in CAPS):</i>"
    )


def build_admin_settings_markup(category: str = "search") -> InlineKeyboardMarkup:
    cat = category if category in ("search", "delivery", "access", "system") else "search"

    def _toggle_btn(label: str, key: str):
        icon = "🟢" if get_bot_setting(key, False) else "⚪"
        state = "ON" if get_bot_setting(key, False) else "OFF"
        return InlineKeyboardButton(f"{icon} {label}: {state}", callback_data=f"bset#toggle#{key}")

    tab_row = [
        InlineKeyboardButton(
            f"{'• ' if cat == tid else ''}{tlabel}",
            callback_data=f"bset#tab#{tid}",
        )
        for tid, tlabel in SETTINGS_TABS
    ]
    rows = [tab_row]

    if cat == "delivery":
        delay = get_bot_setting('DELETE_DELAY_MIN', 10)
        ptt_label = "🔗 Via PM Start" if get_bot_setting('P_TTI_SHOW_OFF', False) else "📂 Direct Channel"
        rows.extend([
            [
                InlineKeyboardButton(ptt_label, callback_data="bset#toggle#P_TTI_SHOW_OFF"),
                _toggle_btn("Protect", "PROTECT_CONTENT"),
            ],
            [
                _toggle_btn("Auto-Del", "AUTO_DELETE"),
                _toggle_btn("Grp Clean", "GROUP_AUTO_CLEAN"),
            ],
            [
                InlineKeyboardButton(f"⏱ Auto-Delete Timer: {delay} min", callback_data="bset#cycle#DELETE_DELAY_MIN"),
            ],
        ])
    elif cat == "access":
        promo_h = get_bot_setting('PROMO_INTERVAL_HOURS', 4)
        u_lim = get_bot_setting('NOTIFY_USERS_LIMIT', 5)
        g_lim = get_bot_setting('NOTIFY_GROUPS_LIMIT', 3)
        rows.extend([
            [
                _toggle_btn("Verify", "IS_VERIFY"),
                _toggle_btn("Auto Promo", "AUTO_PROMO"),
            ],
            [
                _toggle_btn("New File Alert", "NEW_FILE_NOTIFY"),
                InlineKeyboardButton(f"⏰ Promo: Every {promo_h}h", callback_data="bset#cycle#PROMO_INTERVAL_HOURS"),
            ],
            [
                InlineKeyboardButton(f"🔔 Batch: U:{u_lim} G:{g_lim}", callback_data="bset#cycle#NOTIFY_LIMITS"),
                InlineKeyboardButton("📢 Send Promo Now", callback_data="bset#promo_now#0"),
            ],
        ])
    elif cat == "system":
        rows.extend([
            [
                _toggle_btn("Maintenance Mode", "MAINTENANCE_MODE"),
            ],
            [
                InlineKeyboardButton("🔄 Reset All Defaults", callback_data="bset#reset#0"),
            ],
        ])
    else:
        inline_btn = "🌐 Inline: Public" if get_bot_setting('INLINE_PUBLIC', True) else "🔒 Inline: Admins"
        rows.extend([
            [
                _toggle_btn("PM Search", "PM_FILTER_ON"),
                InlineKeyboardButton(inline_btn, callback_data="bset#toggle#INLINE_PUBLIC"),
            ],
            [
                _toggle_btn("Caption Filter", "USE_CAPTION_FILTER"),
                _toggle_btn("Spell Check", "SPELL_CHECK_REPLY"),
            ],
            [
                _toggle_btn("Single Button", "SINGLE_BUTTON"),
            ],
        ])

    rows.append([
        InlineKeyboardButton("‹ Admin Hub", callback_data="start"),
        InlineKeyboardButton("✕ Close", callback_data="close_data"),
    ])
    return InlineKeyboardMarkup(rows)


def extract_time(time_val: str) -> Optional[datetime]:
    """Parse durations like '10m', '2h', '7d' into a UTC-aware datetime for Pyrogram v2 until_date."""
    if not time_val:
        return None
    match = _TIME_UNIT_RE.match(time_val.strip())
    if not match:
        return None
    amount = int(match.group(1))
    unit = match.group(2).lower()
    if amount <= 0:
        return None
    if unit == "m":
        delta = timedelta(minutes=amount)
    elif unit == "h":
        delta = timedelta(hours=amount)
    elif unit == "d":
        delta = timedelta(days=amount)
    else:
        return None
    return datetime.now(timezone.utc) + delta


def extract_user(message, arg_index: int = 1):
    """Extract (user_id_or_username, display_name) from a reply or command argument."""
    reply = getattr(message, "reply_to_message", None)
    if reply and getattr(reply, "from_user", None):
        user = reply.from_user
        return user.id, (user.first_name or "User")

    cmd = getattr(message, "command", None) or []
    if len(cmd) <= arg_index:
        return None, None

    target = str(cmd[arg_index]).strip()
    entities = getattr(message, "entities", None) or []
    for ent in entities:
        if getattr(ent, "type", None) == enums.MessageEntityType.TEXT_MENTION and getattr(ent, "user", None):
            return ent.user.id, (ent.user.first_name or "User")

    if target.lstrip("-").isdigit():
        return int(target), target
    if target.startswith("@") and len(target) >= 4:
        return target, target
    if re.match(r"^[a-zA-Z][a-zA-Z0-9_]{3,}$", target):
        return f"@{target}", f"@{target}"
    return None, None


async def is_chat_admin(client, chat_id: int, user_id: int) -> bool:
    """Shared RAM-cached check for bot admin or group admin/owner."""
    if user_id in ADMINS:
        return True
    key = (chat_id, user_id)
    cached = CHAT_ADMIN_CACHE.get(key)
    if cached is not None:
        return cached
    try:
        member = await client.get_chat_member(chat_id, user_id)
        is_adm = member.status in (enums.ChatMemberStatus.ADMINISTRATOR, enums.ChatMemberStatus.OWNER)
        CHAT_ADMIN_CACHE[key] = is_adm
        return is_adm
    except Exception:
        return False


async def admin_check(message) -> bool:
    """Return True if sender is a bot admin, group admin/owner, or anonymous group admin."""
    if not message or not getattr(message, "chat", None):
        return False
    from_user = getattr(message, "from_user", None)
    if from_user is None:
        sender_chat = getattr(message, "sender_chat", None)
        return bool(sender_chat and sender_chat.id == message.chat.id)
    if from_user.id in ADMINS:
        return True
    if message.chat.type == enums.ChatType.PRIVATE:
        return False
    client = getattr(message, "_client", None)
    if client is None:
        return False
    return await is_chat_admin(client, message.chat.id, from_user.id)


async def admin_filter(_, client, message) -> bool:
    return await admin_check(message)
