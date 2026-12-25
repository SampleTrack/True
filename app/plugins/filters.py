"""Lazy, config-safe Pyrogram custom filters."""

from __future__ import annotations

from pyrogram import filters

from app.config import get_settings
from app.state import state


async def _is_admin(_, __, update) -> bool:
    user = getattr(update, "from_user", None)
    return bool(user and user.id in get_settings().admins)


async def _is_indexed_channel(_, __, message) -> bool:
    channels = get_settings().channels
    return bool(channels and message.chat and message.chat.id in channels)


async def _is_banned_user(_, __, message) -> bool:
    return bool(message.from_user and message.from_user.id in state.banned_users)


async def _is_disabled_chat(_, __, message) -> bool:
    return bool(message.chat and message.chat.id in state.banned_chats)


admin_only = filters.create(_is_admin)
indexed_channel = filters.create(_is_indexed_channel)
banned_user = filters.create(_is_banned_user)
disabled_group = filters.create(_is_disabled_chat)
