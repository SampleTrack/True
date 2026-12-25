"""Access control, group settings cache, admin checks, and user registration."""

from __future__ import annotations

import logging
from typing import Any

from cachetools import TTLCache
from pyrogram.enums import ChatMemberStatus
from pyrogram.errors import ChannelPrivate, PeerIdInvalid, UserNotParticipant

from app.config import get_settings
from app.db.users import db
from app.services.formatting import day_bounds_utc, esc, local_now
from app.state import state
from app.texts import Templates

logger = logging.getLogger(__name__)

SETTINGS_CACHE: TTLCache[int, dict[str, Any]] = TTLCache(maxsize=5_000, ttl=300)
SPAM_CACHE: TTLCache[tuple[int, int], dict[str, Any]] = TTLCache(maxsize=50_000, ttl=120)
_SEEN_USERS: TTLCache[int, bool] = TTLCache(maxsize=50_000, ttl=600)
_SEEN_CHATS: TTLCache[int, bool] = TTLCache(maxsize=10_000, ttl=600)
_SUB_CACHE: TTLCache[tuple[int, int], bool] = TTLCache(maxsize=20_000, ttl=60)
_ADMIN_CACHE: TTLCache[tuple[int, int | str], bool] | None = None


async def touch_user(user_id: int, name: str | None) -> None:
    if user_id in _SEEN_USERS:
        return
    _SEEN_USERS[user_id] = True
    await db.upsert_user(user_id, name)


async def touch_chat(chat_id: int, title: str | None, username: str | None = None) -> None:
    if chat_id in _SEEN_CHATS:
        return
    _SEEN_CHATS[chat_id] = True
    await db.upsert_chat(chat_id, title, username)


def _admin_cache() -> TTLCache[tuple[int, int | str], bool]:
    global _ADMIN_CACHE
    if _ADMIN_CACHE is None:
        _ADMIN_CACHE = TTLCache(maxsize=50_000, ttl=get_settings().admin_cache_ttl)
    return _ADMIN_CACHE


async def get_chat_settings(chat_id: int) -> dict[str, Any]:
    cached = SETTINGS_CACHE.get(chat_id)
    if cached is not None:
        return cached
    settings = await db.get_settings(chat_id)
    SETTINGS_CACHE[chat_id] = settings
    return settings


async def save_group_settings(chat_id: int, key: str, value: Any) -> None:
    settings = dict(await get_chat_settings(chat_id))
    settings[key] = value
    SETTINGS_CACHE[chat_id] = settings
    await db.update_settings(chat_id, settings)


async def is_subscribed(client: Any, user_id: int) -> bool:
    auth_channel = get_settings().auth_channel
    if not auth_channel:
        return True
    cache_key = (auth_channel, int(user_id))
    if _SUB_CACHE.get(cache_key):
        return True
    try:
        member = await client.get_chat_member(auth_channel, int(user_id))
    except UserNotParticipant:
        return False
    except (PeerIdInvalid, ChannelPrivate):
        logger.error("AUTH_CHANNEL is invalid or bot is not an admin there")
        return True
    except Exception:
        logger.exception("Subscription check failed for %s", user_id)
        return True
    subscribed = member.status not in (ChatMemberStatus.BANNED, ChatMemberStatus.LEFT)
    if subscribed:
        _SUB_CACHE[cache_key] = True
    return subscribed


async def check_access(
    client: Any,
    user_id: int,
    *,
    require_subscription: bool = True,
    whitelist_only: bool = False,
) -> tuple[bool, str | None]:
    """Return (allowed, reason) where reason is banned/maintenance/not_authorised/subscribe."""
    if not user_id:
        return False, "not_authorised"
    cfg = get_settings()
    if user_id in cfg.admins:
        return True, None
    if user_id in state.banned_users:
        return False, "banned"
    if state.maintenance_mode:
        return False, "maintenance"
    if whitelist_only and cfg.auth_users and user_id not in cfg.auth_users:
        return False, "not_authorised"
    if require_subscription and cfg.auth_channel and not await is_subscribed(client, user_id):
        return False, "subscribe"
    return True, None


async def is_chat_admin(client: Any, chat_id: int, user_id: int) -> bool:
    if user_id in get_settings().admins:
        return True
    cache = _admin_cache()
    key = (chat_id, user_id)
    cached = cache.get(key)
    if cached is not None:
        return cached
    try:
        member = await client.get_chat_member(chat_id, user_id)
        result = member.status in (ChatMemberStatus.ADMINISTRATOR, ChatMemberStatus.OWNER)
    except Exception:
        result = False
    cache[key] = result
    return result


async def bot_can_delete(client: Any, chat_id: int) -> bool:
    cache = _admin_cache()
    key = (chat_id, "bot_delete")
    cached = cache.get(key)
    if cached is not None:
        return cached
    try:
        member = await client.get_chat_member(chat_id, "me")
        privileges = getattr(member, "privileges", None)
        result = bool(privileges and getattr(privileges, "can_delete_messages", False))
    except Exception:
        result = False
    cache[key] = result
    return result


async def add_new_user(client: Any, user: Any) -> None:
    """Persist user first; Telegram logging must never block registration."""
    created = await db.upsert_user(user.id, user.first_name)
    if not created:
        return
    try:
        now = local_now()
        start, end = day_bounds_utc(now)
        await client.send_message(
            get_settings().log_channel,
            Templates.LOG_TEXT_P.format(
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
