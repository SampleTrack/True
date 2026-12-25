"""Validated, lazy-loaded application configuration."""

from __future__ import annotations

import os
import re
from dataclasses import dataclass
from functools import lru_cache
from string import Formatter

ID_PATTERN = re.compile(r"^-?\d+$")
_CAPTION_FIELDS = {"file_name", "file_size", "file_caption"}


class ConfigError(RuntimeError):
    """Raised when required environment variables are missing or invalid."""


def telegram_url(value: str | None) -> str | None:
    """Accept '@name', 'name', or a full link and return a normalized URL."""
    if not value:
        return None
    cleaned = value.strip()
    if not cleaned:
        return None
    if cleaned.startswith(("https://", "http://", "tg://")):
        return cleaned
    return f"https://t.me/{cleaned.lstrip('@')}"


class _EnvParser:
    def __init__(self) -> None:
        self.errors: list[str] = []

    def fail(self, message: str) -> None:
        self.errors.append(message)

    def str(self, name: str, default: str = "") -> str:
        return (os.environ.get(name) or default).strip()

    def bool(self, name: str, default: bool = False) -> bool:
        raw = os.environ.get(name)
        if raw is None or not str(raw).strip():
            return default
        value = str(raw).strip().lower()
        if value in ("true", "yes", "y", "1", "enable", "on"):
            return True
        if value in ("false", "no", "n", "0", "disable", "off"):
            return False
        self.fail(f"{name} must be a boolean (true/false), got {raw!r}")
        return default

    def int(self, name: str, default: int | None = None, *, required: bool = False) -> int:
        raw = os.environ.get(name)
        if raw is None or not str(raw).strip():
            if required:
                self.fail(f"{name} is required")
                return 0
            return int(default or 0)
        try:
            return int(str(raw).strip())
        except ValueError:
            self.fail(f"{name} must be an integer, got {raw!r}")
            return int(default or 0)

    def peer(self, name: str, *, required: bool = False) -> int | None:
        raw = self.str(name)
        if not raw:
            if required:
                self.fail(f"{name} is required")
            return None
        if not ID_PATTERN.match(raw):
            self.fail(f"{name} must be a numeric chat id (e.g. -1001234567890), got {raw!r}")
            return None
        value = int(raw)
        if value == 0:
            self.fail(f"{name} cannot be 0")
            return None
        return value

    def peer_list(self, name: str) -> list[int]:
        out: list[int] = []
        for chunk in self.str(name).replace(",", " ").split():
            if ID_PATTERN.match(chunk):
                out.append(int(chunk))
            else:
                self.fail(f"{name} contains a non-numeric id: {chunk!r}")
        return out

    def caption(self, name: str, default: str) -> str:
        template = self.str(name, default)
        if not template:
            return default
        fields = {f for _, f, _, _ in Formatter().parse(template) if f}
        unknown = fields - _CAPTION_FIELDS
        if unknown:
            self.fail(
                f"{name} uses unknown fields: {sorted(unknown)}; "
                f"allowed: {sorted(_CAPTION_FIELDS)}"
            )
            return default
        return template


@dataclass(frozen=True, slots=True)
class Settings:
    # Telegram
    session: str
    api_id: int
    api_hash: str
    bot_token: str
    workers: int
    sleep_threshold: int

    # Database
    database_uri: str
    database_name: str
    collection_name: str
    database_quota_bytes: int

    # People and places
    admins: tuple[int, ...]
    auth_users: frozenset[int]
    auth_groups: tuple[int, ...] | None
    channels: tuple[int, ...]
    log_channel: int
    file_channel: int | None
    auth_channel: int | None
    index_req_channel: int
    support_chat: str | None
    update_channel: str | None
    file_forward: str | None
    how_to_verify: str | None

    # Behaviour
    pm_search: bool
    group_search: bool
    pm_search_whitelist_only: bool
    use_caption_filter: bool
    search_page_size: int
    max_search_count: int
    max_query_length: int
    delete_delay: int
    delete_user_query: bool
    protect_content: bool
    spell_check_reply: bool
    single_button: bool
    melcow_new_users: bool
    cache_time: int
    max_list_elm: int
    timezone: str
    daily_report: bool
    admin_cache_ttl: int

    # Verification / shortlinks
    is_verify: bool
    verify_hours: int
    verify_token_ttl_minutes: int
    shortlink_url: str
    shortlink_api: str
    verify2_url: str
    verify2_api: str
    allowed_shortener_hosts: frozenset[str]

    # Captions
    custom_file_caption: str
    batch_file_caption: str

    # Web
    port: int


def load_settings() -> Settings:
    env = _EnvParser()

    session = env.str("SESSION", "Media_search")
    api_id = env.int("API_ID", required=True)
    api_hash = env.str("API_HASH")
    bot_token = env.str("BOT_TOKEN")
    workers = max(1, env.int("WORKERS", 8))
    sleep_threshold = env.int("SLEEP_THRESHOLD", 60)

    if not api_hash:
        env.fail("API_HASH is required")
    if not bot_token:
        env.fail("BOT_TOKEN is required")

    database_uri = env.str("DATABASE_URI")
    database_name = env.str("DATABASE_NAME", "Telegram")
    collection_name = env.str("COLLECTION_NAME", "Telegram_files")
    database_quota_bytes = max(0, env.int("DATABASE_QUOTA_BYTES", 0))

    if not database_uri:
        env.fail("DATABASE_URI is required")
    elif not database_uri.startswith(("mongodb://", "mongodb+srv://")):
        env.fail("DATABASE_URI must start with mongodb:// or mongodb+srv://")

    admins = tuple(env.peer_list("ADMINS"))
    auth_users = frozenset(env.peer_list("AUTH_USERS")) | frozenset(admins)
    raw_auth_groups = env.peer_list("AUTH_GROUPS")
    auth_groups = tuple(raw_auth_groups) if raw_auth_groups else None
    channels = tuple(env.peer_list("CHANNELS"))

    log_channel = env.peer("LOG_CHANNEL", required=True)
    file_channel = env.peer("FILE_CHANNEL")
    auth_channel = env.peer("AUTH_CHANNEL")
    index_req_channel = env.peer("INDEX_REQ_CHANNEL") or (log_channel or 0)

    if not admins:
        env.fail("ADMINS must contain at least one user id")

    is_verify = env.bool("IS_VERIFY", False)
    shortlink_url = env.str("SHORTLINK_URL")
    shortlink_api = env.str("SHORTLINK_API")
    verify2_url = env.str("VERIFY2_URL")
    verify2_api = env.str("VERIFY2_API")

    allowed_hosts = frozenset(
        host.lower()
        for host in env.str("ALLOWED_SHORTENER_HOSTS").replace(",", " ").split()
        if host
    )
    if not allowed_hosts:
        allowed_hosts = frozenset(
            host.lower() for host in (shortlink_url, verify2_url) if host
        )

    if is_verify and not shortlink_url:
        env.fail("SHORTLINK_URL is required when IS_VERIFY is enabled")

    port = env.int("PORT", 8080)
    if not (1 <= port <= 65535):
        env.fail(f"PORT must be between 1 and 65535, got {port}")

    if env.errors:
        details = "\n".join(f"  - {item}" for item in env.errors)
        raise ConfigError(f"Invalid configuration:\n{details}")

    return Settings(
        session=session,
        api_id=api_id,
        api_hash=api_hash,
        bot_token=bot_token,
        workers=workers,
        sleep_threshold=sleep_threshold,
        database_uri=database_uri,
        database_name=database_name,
        collection_name=collection_name,
        database_quota_bytes=database_quota_bytes,
        admins=admins,
        auth_users=auth_users,
        auth_groups=auth_groups,
        channels=channels,
        log_channel=log_channel or 0,
        file_channel=file_channel,
        auth_channel=auth_channel,
        index_req_channel=index_req_channel,
        support_chat=telegram_url(env.str("SUPPORT_CHAT")),
        update_channel=telegram_url(env.str("UPDATE_CHANNEL")),
        file_forward=telegram_url(env.str("FILE_FORWARD")),
        how_to_verify=telegram_url(env.str("HOW_TO_VERIFY")),
        pm_search=env.bool("PM_SEARCH", True),
        group_search=env.bool("GROUP_SEARCH", True),
        pm_search_whitelist_only=env.bool("PM_SEARCH_WHITELIST_ONLY", False),
        use_caption_filter=env.bool("USE_CAPTION_FILTER", False),
        search_page_size=max(1, min(20, env.int("SEARCH_PAGE_SIZE", 10))),
        max_search_count=max(50, env.int("MAX_SEARCH_COUNT", 500)),
        max_query_length=max(10, env.int("MAX_QUERY_LENGTH", 100)),
        delete_delay=max(0, env.int("DELETE_DELAY", 600)),
        delete_user_query=env.bool("DELETE_USER_QUERY", False),
        protect_content=env.bool("PROTECT_CONTENT", False),
        spell_check_reply=env.bool("SPELL_CHECK_REPLY", True),
        single_button=env.bool("SINGLE_BUTTON", True),
        melcow_new_users=env.bool("MELCOW_NEW_USERS", False),
        cache_time=max(0, env.int("CACHE_TIME", 15)),
        max_list_elm=max(0, env.int("MAX_LIST_ELM", 0)),
        timezone=env.str("TIMEZONE", "Asia/Kolkata"),
        daily_report=env.bool("DAILY_REPORT", True),
        admin_cache_ttl=max(30, env.int("ADMIN_CACHE_TTL", 300)),
        is_verify=is_verify,
        verify_hours=max(1, env.int("VERIFY_HOURS", 12)),
        verify_token_ttl_minutes=max(5, env.int("VERIFY_TOKEN_TTL_MINUTES", 30)),
        shortlink_url=shortlink_url,
        shortlink_api=shortlink_api,
        verify2_url=verify2_url,
        verify2_api=verify2_api,
        allowed_shortener_hosts=allowed_hosts,
        custom_file_caption=env.caption("CUSTOM_FILE_CAPTION", "{file_name}"),
        batch_file_caption=env.caption("BATCH_FILE_CAPTION", "{file_name}"),
        port=port,
    )


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    """Return the cached Settings instance, validating on first access."""
    return load_settings()
