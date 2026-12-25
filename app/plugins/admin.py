"""Admin commands: group registration, bans, chat management, stats, exports, maintenance."""

from __future__ import annotations

import csv
import io
import logging

from pyrogram import Client, filters
from pyrogram.errors import ChatAdminRequired, PeerIdInvalid
from pyrogram.types import InlineKeyboardButton, InlineKeyboardMarkup

from app.config import get_settings
from app.db.media import count_documents
from app.db.users import db
from app.plugins.filters import admin_only
from app.services.formatting import day_bounds_utc, esc, get_size, local_now
from app.state import state
from app.texts import Templates

logger = logging.getLogger(__name__)


def support_markup() -> InlineKeyboardMarkup | None:
    support_chat = get_settings().support_chat
    if not support_chat:
        return None
    return InlineKeyboardMarkup([[InlineKeyboardButton("Support", url=support_chat)]])


@Client.on_message(filters.new_chat_members & filters.group)
async def register_group(client, message) -> None:
    if not state.bot_id:
        return

    added_ids = {member.id for member in message.new_chat_members}
    if state.bot_id not in added_ids:
        return

    created = await db.upsert_chat(
        message.chat.id,
        message.chat.title,
        message.chat.username,
    )

    if message.chat.id in state.banned_chats:
        try:
            await message.reply_text(
                "<b>This chat is disabled.</b>\nContact support for more information.",
                reply_markup=support_markup(),
            )
        finally:
            try:
                await client.leave_chat(message.chat.id)
                await db.mark_chat_inactive(message.chat.id)
            except Exception:
                logger.exception("Could not leave banned group %s", message.chat.id)
        return

    if not created:
        return

    try:
        members: int | str = await client.get_chat_members_count(message.chat.id)
    except Exception:
        members = "unknown"

    now = local_now()
    start, end = day_bounds_utc(now)
    added_by = message.from_user.mention if message.from_user else "Anonymous"

    try:
        await client.send_message(
            get_settings().log_channel,
            Templates.LOG_TEXT_G.format(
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
        logger.exception("New-group log failed for %s", message.chat.id)


@Client.on_message(filters.command("leave") & admin_only)
async def leave_chat(client, message) -> None:
    if len(message.command) != 2:
        await message.reply_text("Usage: <code>/leave chat_id</code>")
        return

    try:
        chat_id = int(message.command[1])
    except ValueError:
        await message.reply_text("Chat ID must be numeric.")
        return

    try:
        await client.send_message(
            chat_id,
            "<b>The bot administrator asked me to leave this chat.</b>",
            reply_markup=support_markup(),
        )
        await client.leave_chat(chat_id)
        await db.mark_chat_inactive(chat_id)
        await message.reply_text(f"Left <code>{chat_id}</code>.")
    except Exception:
        logger.exception("Could not leave chat %s", chat_id)
        await message.reply_text("Could not leave that chat. Check the ID and permissions.")


@Client.on_message(filters.command("disable") & admin_only)
async def disable_chat(client, message) -> None:
    parts = message.text.split(None, 2)
    if len(parts) < 2:
        await message.reply_text("Usage: <code>/disable chat_id reason</code>")
        return

    try:
        chat_id = int(parts[1])
    except ValueError:
        await message.reply_text("Chat ID must be numeric.")
        return

    reason = parts[2].strip() if len(parts) == 3 else "No reason provided"
    await db.disable_chat(chat_id, reason)
    state.banned_chats.add(chat_id)
    await message.reply_text("Chat disabled successfully.")

    try:
        await client.send_message(
            chat_id,
            f"<b>This chat has been disabled.</b>\nReason: <code>{esc(reason)}</code>",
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


@Client.on_message(filters.command("enable") & admin_only)
async def enable_chat(client, message) -> None:
    if len(message.command) != 2:
        await message.reply_text("Usage: <code>/enable chat_id</code>")
        return

    try:
        chat_id = int(message.command[1])
    except ValueError:
        await message.reply_text("Chat ID must be numeric.")
        return

    if not await db.find_chat(chat_id):
        await message.reply_text("That chat is not in the database.")
        return

    await db.re_enable_chat(chat_id)
    state.banned_chats.discard(chat_id)
    await message.reply_text("Chat enabled successfully.")


@Client.on_message(filters.command("stats") & admin_only)
async def statistics(client, message) -> None:
    status = await message.reply_text("Fetching statistics…")

    files = await count_documents()
    users = await db.total_users_count()
    chats = await db.total_chat_count()
    used_bytes = await db.get_db_size()
    quota = get_settings().database_quota_bytes

    free = get_size(max(0, quota - used_bytes)) if quota else "Not configured"

    await status.edit_text(
        Templates.STATUS_TXT.format(
            files=files,
            users=users,
            chats=chats,
            used=get_size(used_bytes),
            free=free,
        )
    )


@Client.on_message(filters.command("invite") & admin_only)
async def create_invite(client, message) -> None:
    if len(message.command) != 2:
        await message.reply_text("Usage: <code>/invite chat_id</code>")
        return

    try:
        chat_id = int(message.command[1])
    except ValueError:
        await message.reply_text("Chat ID must be numeric.")
        return

    try:
        invite = await client.create_chat_invite_link(chat_id)
    except ChatAdminRequired:
        await message.reply_text("The bot needs permission to create invite links.")
        return
    except Exception:
        logger.exception("Could not create invite for %s", chat_id)
        await message.reply_text("Invite-link generation failed.")
        return

    await message.reply_text(f"Invite link:\n{invite.invite_link}")


async def _resolve_user_target(client, raw: str) -> tuple[int | None, str]:
    """Resolve user via Telegram or fall back to numeric user ID."""
    numeric_id: int | None = None
    value: int | str = raw
    try:
        numeric_id = int(raw)
        value = numeric_id
    except ValueError:
        pass

    try:
        user = await client.get_users(value)
        return user.id, user.mention
    except (PeerIdInvalid, IndexError):
        if numeric_id is not None:
            return numeric_id, f"<code>{numeric_id}</code>"
        return None, raw
    except Exception:
        logger.exception("Could not resolve user %r", raw)
        if numeric_id is not None:
            return numeric_id, f"<code>{numeric_id}</code>"
        return None, raw


@Client.on_message(filters.command("ban") & admin_only)
async def ban_user(client, message) -> None:
    parts = message.text.split(None, 2)
    if len(parts) < 2:
        await message.reply_text("Usage: <code>/ban user_id reason</code>")
        return

    user_id, label = await _resolve_user_target(client, parts[1])
    if user_id is None:
        await message.reply_text(
            "User not found. Provide a numeric user ID or known username."
        )
        return

    reason = parts[2].strip() if len(parts) == 3 else "No reason provided"
    status = await db.get_ban_status(user_id)

    if status.get("is_banned"):
        await message.reply_text(
            f"{label} is already banned.\nReason: <code>{esc(status.get('ban_reason'))}</code>"
        )
        return

    await db.ban_user(user_id, reason)
    state.banned_users.add(user_id)
    await message.reply_text(f"Successfully banned {label}.")


@Client.on_message(filters.command("unban") & admin_only)
async def unban_user(client, message) -> None:
    if len(message.command) != 2:
        await message.reply_text("Usage: <code>/unban user_id</code>")
        return

    user_id, label = await _resolve_user_target(client, message.command[1])
    if user_id is None:
        await message.reply_text("User not found.")
        return

    status = await db.get_ban_status(user_id)
    if not status.get("is_banned"):
        await message.reply_text(f"{label} is not banned.")
        return

    await db.remove_ban(user_id)
    state.banned_users.discard(user_id)
    await message.reply_text(f"Successfully unbanned {label}.")


@Client.on_message(filters.command("users") & admin_only)
async def export_users(client, message) -> None:
    status = await message.reply_text("Creating user export…")
    output = io.StringIO()
    writer = csv.writer(output)
    writer.writerow(["user_id", "name", "is_banned", "ban_reason"])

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
    await message.reply_document(data, caption="User database export")
    await status.delete()


@Client.on_message(filters.command("chats") & admin_only)
async def export_chats(client, message) -> None:
    status = await message.reply_text("Creating chat export…")
    output = io.StringIO()
    writer = csv.writer(output)
    writer.writerow(["chat_id", "title", "is_disabled", "reason"])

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
    await message.reply_document(data, caption="Chat database export")
    await status.delete()


@Client.on_message(filters.command("maintenance") & admin_only)
async def maintenance_command(client, message) -> None:
    if len(message.command) == 1:
        mode = "ON" if state.maintenance_mode else "OFF"
        await message.reply_text(f"Maintenance mode is <b>{mode}</b>.")
        return

    requested = message.command[1].strip().lower()
    if requested not in {"on", "off"}:
        await message.reply_text(
            "Usage: <code>/maintenance on</code> or <code>/maintenance off</code>"
        )
        return

    enabled = requested == "on"
    await db.set_maintenance(enabled)
    state.maintenance_mode = enabled
    await message.reply_text(f"Maintenance mode turned <b>{requested.upper()}</b>.")


@Client.on_message(filters.command("logs") & admin_only)
async def logs_command(client, message) -> None:
    from app.bot import get_recent_logs

    content = get_recent_logs()
    if not content:
        await message.reply_text("No log entries recorded yet.")
        return

    data = io.BytesIO(content.encode("utf-8"))
    data.name = "bot_logs.txt"
    await message.reply_document(data, caption="Recent bot logs (last 500 lines)")
