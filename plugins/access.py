"""Replaces the old banned.py: one guard for banned users and disabled chats."""

import logging

from pyrogram import Client, filters
from pyrogram.types import InlineKeyboardButton, InlineKeyboardMarkup, Message

from database.users_chats_db import db
from info import DELETE_DELAY, SUPPORT_CHAT
from utils import esc, schedule_delete, temp

logger = logging.getLogger(__name__)

_notified_chats: set[int] = set()


async def _is_banned_user(_, __, message: Message) -> bool:
    return bool(message.from_user and message.from_user.id in temp.BANNED_USERS)


async def _is_disabled_chat(_, __, message: Message) -> bool:
    return message.chat.id in temp.BANNED_CHATS


banned_user = filters.create(_is_banned_user)
disabled_group = filters.create(_is_disabled_chat)


def support_buttons() -> InlineKeyboardMarkup | None:
    if not SUPPORT_CHAT:
        return None
    return InlineKeyboardMarkup([[InlineKeyboardButton("Support", url=SUPPORT_CHAT)]])


@Client.on_message(filters.private & banned_user & filters.incoming, group=-2)
async def ban_reply(client, message: Message) -> None:
    status = await db.get_ban_status(message.from_user.id)
    reason = esc(status.get("ban_reason") or "No reason provided")
    reply = await message.reply_text(
        f"<b>You are banned from using this bot.</b>\nReason: <code>{reason}</code>"
    )
    await schedule_delete(reply, 60)
    message.stop_propagation()


@Client.on_message(filters.group & disabled_group & filters.incoming, group=-2)
async def disabled_chat_reply(client, message: Message) -> None:
    chat_id = message.chat.id
    if chat_id in _notified_chats:
        message.stop_propagation()
        return
    _notified_chats.add(chat_id)

    status = await db.get_chat_status(chat_id)
    reason = esc(status.get("reason") or "No reason provided")
    try:
        sent = await message.reply_text(
            "<b>This chat is not allowed.</b>\n"
            f"Reason: <code>{reason}</code>\n\n"
            "Contact support if you think this is a mistake.",
            reply_markup=support_buttons(),
        )
        await schedule_delete(sent, DELETE_DELAY or 600)
    except Exception:
        logger.exception("Could not reply in disabled chat %s", chat_id)
    try:
        await client.leave_chat(chat_id)
        await db.mark_chat_inactive(chat_id)
    except Exception:
        logger.exception("Could not leave disabled chat %s", chat_id)
    message.stop_propagation()
