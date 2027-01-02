import html

from pyrogram import Client, enums, filters
from pyrogram.types import InlineKeyboardButton, InlineKeyboardMarkup, Message

from database.users_chats_db import db
from info import SUPPORT_CHAT
from utils import temp


async def banned_users(_, client, message: Message):
    return message.from_user is not None and message.from_user.id in temp.BANNED_USERS


banned_user = filters.create(banned_users)


async def disabled_chat(_, client, message: Message):
    return message.chat.id in temp.BANNED_CHATS


disabled_group = filters.create(disabled_chat)


@Client.on_message(filters.private & banned_user & filters.incoming)
async def ban_reply(bot, message):
    ban = await db.get_ban_status(message.from_user.id)
    reason = html.escape(str(ban.get("ban_reason", "Policy violation")))
    markup = InlineKeyboardMarkup([[InlineKeyboardButton("💬 Support", url=SUPPORT_CHAT)]]) if SUPPORT_CHAT else None
    await message.reply(
        "<b>🚫 Access Restricted</b>\n\n"
        f"<blockquote>You are banned from using this bot.\n<b>Reason:</b> <code>{reason}</code></blockquote>",
        parse_mode=enums.ParseMode.HTML,
        reply_markup=markup,
    )


@Client.on_message(filters.group & disabled_group & filters.incoming)
async def grp_bd(bot, message):
    reply_markup = InlineKeyboardMarkup([[InlineKeyboardButton("💬 Support", url=SUPPORT_CHAT)]]) if SUPPORT_CHAT else None
    vazha = await db.get_chat(message.chat.id)
    reason = vazha.get('reason', 'No reason provided') if isinstance(vazha, dict) else 'No reason provided'
    k = await message.reply(
        text=(
            "<b>🚫 Chat Not Allowed</b>\n\n"
            "<blockquote>Admins restricted this bot from operating here.\n"
            f"<b>Reason:</b> <code>{html.escape(str(reason))}</code></blockquote>"
        ),
        parse_mode=enums.ParseMode.HTML,
        reply_markup=reply_markup,
    )
    try:
        await k.pin()
    except Exception:
        pass
    await bot.leave_chat(message.chat.id)
