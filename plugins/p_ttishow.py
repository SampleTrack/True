import csv
import io
import logging

from pyrogram import Client, filters
from pyrogram.errors import (
    ChatAdminRequired,
    PeerIdInvalid,
)
from pyrogram.types import InlineKeyboardButton, InlineKeyboardMarkup

from database.ia_filterdb import count_documents
from database.users_chats_db import db
from info import (
    ADMINS,
    DATABASE_QUOTA_BYTES,
    LOG_CHANNEL,
    SUPPORT_CHAT,
)
from Script import script
from utils import (
    day_bounds_utc,
    esc,
    get_size,
    local_now,
    temp,
)

logger = logging.getLogger(__name__)


def support_markup():
    if not SUPPORT_CHAT:
        return None
    return InlineKeyboardMarkup(
        [[InlineKeyboardButton("Support", url=SUPPORT_CHAT)]]
    )


@Client.on_message(filters.new_chat_members & filters.group)
async def register_group(client, message):
    if not temp.ME:
        return

    added_ids = {
        member.id
        for member in message.new_chat_members
    }
    if temp.ME not in added_ids:
        return

    created = await db.upsert_chat(
        message.chat.id,
        message.chat.title,
        message.chat.username,
    )

    if message.chat.id in temp.BANNED_CHATS:
        try:
            await message.reply_text(
                "<b>This chat is disabled.</b>\n"
                "Contact support for more information.",
                reply_markup=support_markup(),
            )
        finally:
            try:
                await client.leave_chat(message.chat.id)
                await db.mark_chat_inactive(message.chat.id)
            except Exception:
                logger.exception(
                    "Could not leave banned group %s",
                    message.chat.id,
                )
        return

    if not created:
        return

    try:
        members = await client.get_chat_members_count(
            message.chat.id
        )
    except Exception:
        members = "unknown"

    now = local_now()
    start, end = day_bounds_utc(now)
    added_by = (
        message.from_user.mention
        if message.from_user
        else "Anonymous"
    )

    try:
        await client.send_message(
            LOG_CHANNEL,
            script.LOG_TEXT_G.format(
                title=esc(message.chat.title),
                chat_id=message.chat.id,
                username=esc(message.chat.username or "none"),
                members=members,
                total=await db.total_chat_count(),
                today_count=await db.daily_chats_count(start, end),
                added_by=added_by,
                date=now.strftime("%d-%m-%Y"),
                time=now.strftime("%I:%M:%S %p"),
            ),
        )
    except Exception:
        logger.exception(
            "New-group log failed for %s",
            message.chat.id,
        )


@Client.on_message(
    filters.command("leave")
    & filters.user(ADMINS)
)
async def leave_chat(client, message):
    if len(message.command) != 2:
        return await message.reply_text(
            "Usage: <code>/leave chat_id</code>"
        )

    try:
        chat_id = int(message.command[1])
    except ValueError:
        return await message.reply_text("Chat ID must be numeric.")

    try:
        await client.send_message(
            chat_id,
            "<b>The bot administrator asked me to leave this chat.</b>",
            reply_markup=support_markup(),
        )
        await client.leave_chat(chat_id)
        await db.mark_chat_inactive(chat_id)
        await message.reply_text(
            f"Left <code>{chat_id}</code>."
        )
    except Exception:
        logger.exception("Could not leave chat %s", chat_id)
        await message.reply_text(
            "Could not leave that chat. Check the ID and permissions."
        )


@Client.on_message(
    filters.command("disable")
    & filters.user(ADMINS)
)
async def disable_chat(client, message):
    parts = message.text.split(None, 2)
    if len(parts) < 2:
        return await message.reply_text(
            "Usage: <code>/disable chat_id reason</code>"
        )

    try:
        chat_id = int(parts[1])
    except ValueError:
        return await message.reply_text("Chat ID must be numeric.")

    reason = parts[2].strip() if len(parts) == 3 else "No reason provided"
    await db.disable_chat(chat_id, reason)
    temp.BANNED_CHATS.add(chat_id)

    await message.reply_text("Chat disabled successfully.")

    try:
        await client.send_message(
            chat_id,
            "<b>This chat has been disabled.</b>\n"
            f"Reason: <code>{esc(reason)}</code>",
            reply_markup=support_markup(),
        )
        await client.leave_chat(chat_id)
        await db.mark_chat_inactive(chat_id)
    except Exception:
        logger.warning(
            "Chat %s disabled in DB but could not be notified/left",
            chat_id,
            exc_info=True,
        )


@Client.on_message(
    filters.command("enable")
    & filters.user(ADMINS)
)
async def enable_chat(client, message):
    if len(message.command) != 2:
        return await message.reply_text(
            "Usage: <code>/enable chat_id</code>"
        )

    try:
        chat_id = int(message.command[1])
    except ValueError:
        return await message.reply_text("Chat ID must be numeric.")

    if not await db.find_chat(chat_id):
        return await message.reply_text("That chat is not in the database.")

    await db.re_enable_chat(chat_id)
    temp.BANNED_CHATS.discard(chat_id)
    await message.reply_text("Chat enabled successfully.")


@Client.on_message(
    filters.command("stats")
    & filters.user(ADMINS)
)
async def statistics(client, message):
    status = await message.reply_text("Fetching statistics…")

    files = await count_documents()
    users = await db.total_users_count()
    chats = await db.total_chat_count()
    used_bytes = await db.get_db_size()

    if DATABASE_QUOTA_BYTES:
        free = get_size(
            max(0, DATABASE_QUOTA_BYTES - used_bytes)
        )
    else:
        free = "Not configured"

    await status.edit_text(
        script.STATUS_TXT.format(
            files=files,
            users=users,
            chats=chats,
            used=get_size(used_bytes),
            free=free,
        )
    )


@Client.on_message(
    filters.command("invite")
    & filters.user(ADMINS)
)
async def create_invite(client, message):
    if len(message.command) != 2:
        return await message.reply_text(
            "Usage: <code>/invite chat_id</code>"
        )

    try:
        chat_id = int(message.command[1])
    except ValueError:
        return await message.reply_text("Chat ID must be numeric.")

    try:
        invite = await client.create_chat_invite_link(chat_id)
    except ChatAdminRequired:
        return await message.reply_text(
            "The bot needs permission to create invite links."
        )
    except Exception:
        logger.exception(
            "Could not create invite for %s",
            chat_id,
        )
        return await message.reply_text(
            "Invite-link generation failed."
        )

    await message.reply_text(
        f"Invite link:\n{invite.invite_link}"
    )


async def resolve_user(client, raw: str):
    try:
        value = int(raw)
    except ValueError:
        value = raw

    try:
        return await client.get_users(value)
    except (PeerIdInvalid, IndexError):
        return None
    except Exception:
        logger.exception("Could not resolve user %r", raw)
        return None


@Client.on_message(
    filters.command("ban")
    & filters.user(ADMINS)
)
async def ban_user(client, message):
    parts = message.text.split(None, 2)
    if len(parts) < 2:
        return await message.reply_text(
            "Usage: <code>/ban user_id reason</code>"
        )

    user = await resolve_user(client, parts[1])
    if not user:
        return await message.reply_text(
            "User not found. The bot must have encountered the user before."
        )

    reason = parts[2].strip() if len(parts) == 3 else "No reason provided"
    status = await db.get_ban_status(user.id)

    if status.get("is_banned"):
        return await message.reply_text(
            f"{user.mention} is already banned.\n"
            f"Reason: <code>{esc(status.get('ban_reason'))}</code>"
        )

    await db.upsert_user(
        user.id,
        user.first_name or user.username,
    )
    await db.ban_user(user.id, reason)
    temp.BANNED_USERS.add(user.id)

    await message.reply_text(
        f"Successfully banned {user.mention}."
    )


@Client.on_message(
    filters.command("unban")
    & filters.user(ADMINS)
)
async def unban_user(client, message):
    if len(message.command) != 2:
        return await message.reply_text(
            "Usage: <code>/unban user_id</code>"
        )

    user = await resolve_user(client, message.command[1])
    if not user:
        return await message.reply_text("User not found.")

    status = await db.get_ban_status(user.id)
    if not status.get("is_banned"):
        return await message.reply_text(
            f"{user.mention} is not banned."
        )

    await db.remove_ban(user.id)
    temp.BANNED_USERS.discard(user.id)
    await message.reply_text(
        f"Successfully unbanned {user.mention}."
    )


@Client.on_message(
    filters.command("users")
    & filters.user(ADMINS)
)
async def export_users(client, message):
    status = await message.reply_text("Creating user export…")
    output = io.StringIO()
    writer = csv.writer(output)
    writer.writerow(
        ["user_id", "name", "is_banned", "ban_reason"]
    )

    async for user in db.get_all_users():
        ban = user.get("ban_status") or {}
        writer.writerow(
            [
                user.get("id"),
                user.get("name", ""),
                bool(ban.get("is_banned", False)),
                ban.get("ban_reason", ""),
            ]
        )

    data = io.BytesIO(output.getvalue().encode("utf-8"))
    data.name = "users.csv"
    await message.reply_document(
        data,
        caption="User database export",
    )
    await status.delete()


@Client.on_message(
    filters.command("chats")
    & filters.user(ADMINS)
)
async def export_chats(client, message):
    status = await message.reply_text("Creating chat export…")
    output = io.StringIO()
    writer = csv.writer(output)
    writer.writerow(
        ["chat_id", "title", "is_disabled", "reason"]
    )

    async for chat in db.get_all_chats():
        chat_status = chat.get("chat_status") or {}
        writer.writerow(
            [
                chat.get("id"),
                chat.get("title", ""),
                bool(chat_status.get("is_disabled", False)),
                chat_status.get("reason", ""),
            ]
        )

    data = io.BytesIO(output.getvalue().encode("utf-8"))
    data.name = "chats.csv"
    await message.reply_document(
        data,
        caption="Chat database export",
    )
    await status.delete()


@Client.on_message(
    filters.command("logs")
    & filters.user(ADMINS)
)
async def logs_command(client, message):
    await message.reply_text(
        "Logs are written to stdout. Open your Render, Docker or server "
        "dashboard to view them. Secrets are not sent through Telegram."
    )