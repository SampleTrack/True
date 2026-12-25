"""Global access guard for banned users and disabled groups."""

from __future__ import annotations

import logging

from pyrogram import Client, filters
from pyrogram.types import InlineKeyboardButton, InlineKeyboardMarkup, Message

from app.config import get_settings
from app.db.users import db
from app.plugins.filters import banned_user, disabled_group
from app.services.deletion import schedule_delete
from app.services.formatting import esc

logger = logging.getLogger(__name__)

_notified_chats: set[int] = set()


def support_buttons() -> InlineKeyboardMarkup | None:
    support_chat = get_settings().support_chat
    if not support_chat:
        return None
    return InlineKeyboardMarkup([[InlineKeyboardButton("Support", url=support_chat)]])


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
        await schedule_delete(sent, get_settings().delete_delay or 600)
    except Exception:
        logger.exception("Could not reply in disabled chat %s", chat_id)
    try:
        await client.leave_chat(chat_id)
        await db.mark_chat_inactive(chat_id)
    except Exception:
        logger.exception("Could not leave disabled chat %s", chat_id)
    message.stop_propagation()
