"""Validated configuration layer.

Every value is parsed once, validated once, and errors are reported together
instead of crashing on the first bad variable.
"""

import os
import re
import sys
from string import Formatter
from urllib.parse import urlparse

ID_PATTERN = re.compile(r"^-?\d+$")
_ERRORS: list[str] = []


class ConfigError(RuntimeError):
    pass


def _fail(message: str) -> None:
    _ERRORS.append(message)


def _str(name: str, default: str = "") -> str:
    return (os.environ.get(name) or default).strip()


def _bool(name: str, default: bool = False) -> bool:
    raw = os.environ.get(name)
    if raw is None or not str(raw).strip():
        return default
    value = str(raw).strip().lower()
    if value in ("true", "yes", "y", "1", "enable", "on"):
        return True
    if value in ("false", "no", "n", "0", "disable", "off"):
        return False
    _fail(f"{name} must be a boolean (true/false), got {raw!r}")
    return default


def _int(name: str, default: int | None = None, required: bool = False) -> int:
    raw = os.environ.get(name)
    if raw is None or not str(raw).strip():
        if required:
            _fail(f"{name} is required")
            return 0
        return int(default or 0)
    try:
        return int(str(raw).strip())
    except ValueError:
        _fail(f"{name} must be an integer, got {raw!r}")
        return int(default or 0)


def _peer(name: str, required: bool = False) -> int | None:
    """A channel/chat id. Returns None when unset, never 0."""
    raw = _str(name)
    if not raw:
        if required:
            _fail(f"{name} is required")
        return None
    if not ID_PATTERN.match(raw):
        _fail(f"{name} must be a numeric chat id (e.g. -1001234567890), got {raw!r}")
        return None
    value = int(raw)
    if value == 0:
        _fail(f"{name} cannot be 0")
        return None
    return value


def _peer_list(name: str) -> list[int]:
    out: list[int] = []
    for chunk in _str(name).replace(",", " ").split():
        if ID_PATTERN.match(chunk):
            out.append(int(chunk))
        else:
            _fail(f"{name} contains a non-numeric id: {chunk!r}")
    return out


def telegram_url(value: str | None) -> str | None:
    """Accept '@name', 'name' or a full link and always return a valid URL."""
    if not value:
        return None
    value = value.strip()
    if value.startswith(("https://", "http://", "tg://")):
        return value
    return f"https://t.me/{value.lstrip('@')}"


def _caption(name: str, default: str, allowed: set[str]) -> str:
    template = _str(name, default)
    if not template:
        return default
    fields = {f for _, f, _, _ in Formatter().parse(template) if f}
    unknown = fields - allowed
    if unknown:
        _fail(
            f"{name} uses unknown fields: {sorted(unknown)}; allowed: {sorted(allowed)}"
        )
        return default
    return template


# --------------------------------------------------------------------------- #
# Telegram
# --------------------------------------------------------------------------- #
SESSION = _str("SESSION", "Media_search")
API_ID = _int("API_ID", required=True)
API_HASH = _str("API_HASH")
BOT_TOKEN = _str("BOT_TOKEN")
WORKERS = max(1, _int("WORKERS", 8))
SLEEP_THRESHOLD = _int("SLEEP_THRESHOLD", 60)

if not API_HASH:
    _fail("API_HASH is required")
if not BOT_TOKEN:
    _fail("BOT_TOKEN is required")

# --------------------------------------------------------------------------- #
# Database
# --------------------------------------------------------------------------- #
DATABASE_URI = _str("DATABASE_URI")
DATABASE_NAME = _str("DATABASE_NAME", "Telegram")
COLLECTION_NAME = _str("COLLECTION_NAME", "Telegram_files")
DATABASE_QUOTA_BYTES = _int("DATABASE_QUOTA_BYTES", 0)

if not DATABASE_URI:
    _fail("DATABASE_URI is required")
elif not DATABASE_URI.startswith(("mongodb://", "mongodb+srv://")):
    _fail("DATABASE_URI must start with mongodb:// or mongodb+srv://")

# --------------------------------------------------------------------------- #
# People and places
# --------------------------------------------------------------------------- #
ADMINS = _peer_list("ADMINS")
AUTH_USERS = set(_peer_list("AUTH_USERS")) | set(ADMINS)
AUTH_GROUPS = _peer_list("AUTH_GROUPS") or None
CHANNELS = _peer_list("CHANNELS")

LOG_CHANNEL = _peer("LOG_CHANNEL", required=True)
FILE_CHANNEL = _peer("FILE_CHANNEL")
AUTH_CHANNEL = _peer("AUTH_CHANNEL")
INDEX_REQ_CHANNEL = _peer("INDEX_REQ_CHANNEL") or LOG_CHANNEL

SUPPORT_CHAT = telegram_url(_str("SUPPORT_CHAT"))
UPDATE_CHANNEL = telegram_url(_str("UPDATE_CHANNEL"))
FILE_FORWARD = telegram_url(_str("FILE_FORWARD"))
HOW_TO_VERIFY = telegram_url(_str("HOW_TO_VERIFY"))

if not ADMINS:
    _fail("ADMINS must contain at least one user id")

# --------------------------------------------------------------------------- #
# Behaviour
# --------------------------------------------------------------------------- #
PM_SEARCH = _bool("PM_SEARCH", True)
GROUP_SEARCH = _bool("GROUP_SEARCH", True)
PM_SEARCH_WHITELIST_ONLY = _bool("PM_SEARCH_WHITELIST_ONLY", False)
USE_CAPTION_FILTER = _bool("USE_CAPTION_FILTER", False)
SEARCH_PAGE_SIZE = max(1, min(20, _int("SEARCH_PAGE_SIZE", 10)))
MAX_SEARCH_COUNT = max(50, _int("MAX_SEARCH_COUNT", 500))
MAX_QUERY_LENGTH = max(10, _int("MAX_QUERY_LENGTH", 100))
DELETE_DELAY = max(0, _int("DELETE_DELAY", 600))
DELETE_USER_QUERY = _bool("DELETE_USER_QUERY", False)
PROTECT_CONTENT = _bool("PROTECT_CONTENT", False)
SPELL_CHECK_REPLY = _bool("SPELL_CHECK_REPLY", True)
SINGLE_BUTTON = _bool("SINGLE_BUTTON", True)
MELCOW_NEW_USERS = _bool("MELCOW_NEW_USERS", False)
CACHE_TIME = max(0, _int("CACHE_TIME", 15))
MAX_LIST_ELM = _int("MAX_LIST_ELM", 0)
TIMEZONE = _str("TIMEZONE", "Asia/Kolkata")
DAILY_REPORT = _bool("DAILY_REPORT", True)
ADMIN_CACHE_TTL = max(30, _int("ADMIN_CACHE_TTL", 300))

# --------------------------------------------------------------------------- #
# Verification / shortlinks
# --------------------------------------------------------------------------- #
IS_VERIFY = _bool("IS_VERIFY", False)
VERIFY_HOURS = max(1, _int("VERIFY_HOURS", 12))
VERIFY_TOKEN_TTL_MINUTES = max(5, _int("VERIFY_TOKEN_TTL_MINUTES", 30))
SHORTLINK_URL = _str("SHORTLINK_URL")
SHORTLINK_API = _str("SHORTLINK_API")
VERIFY2_URL = _str("VERIFY2_URL")
VERIFY2_API = _str("VERIFY2_API")


def _extract_host(value: str) -> str:
    value = value.strip().lower()
    if not value:
        return ""
    return (
        urlparse(value if "://" in value else f"https://{value}").netloc or value
    ).lower()


ALLOWED_SHORTENER_HOSTS = {
    _extract_host(host)
    for host in _str("ALLOWED_SHORTENER_HOSTS").replace(",", " ").split()
    if host
}
if not ALLOWED_SHORTENER_HOSTS:
    ALLOWED_SHORTENER_HOSTS = {
        h for h in (_extract_host(SHORTLINK_URL), _extract_host(VERIFY2_URL)) if h
    }

if IS_VERIFY and not SHORTLINK_URL:
    _fail("SHORTLINK_URL is required when IS_VERIFY is enabled")

# --------------------------------------------------------------------------- #
# Captions
# --------------------------------------------------------------------------- #
_CAPTION_FIELDS = {"file_name", "file_size", "file_caption"}
CUSTOM_FILE_CAPTION = _caption("CUSTOM_FILE_CAPTION", "{file_name}", _CAPTION_FIELDS)
BATCH_FILE_CAPTION = _caption("BATCH_FILE_CAPTION", "{file_name}", _CAPTION_FIELDS)

# --------------------------------------------------------------------------- #
# Web
# --------------------------------------------------------------------------- #
PORT = _int("PORT", 8080)
if not (1 <= PORT <= 65535):
    _fail(f"PORT must be between 1 and 65535, got {PORT}")

BOT_VERSION = "6.1.0"

if _ERRORS:
    print("Configuration errors:", file=sys.stderr)
    for item in _ERRORS:
        print(f"  - {item}", file=sys.stderr)
    raise ConfigError("Invalid configuration. Fix the variables listed above.")
