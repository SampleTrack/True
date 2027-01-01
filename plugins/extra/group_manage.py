import asyncio
import html
import logging
from datetime import datetime, timedelta, timezone

from pyrogram import Client, enums, filters
from pyrogram.errors import ChatAdminRequired, ChatWriteForbidden, FloodWait, UserAdminInvalid
from pyrogram.types import ChatPermissions, Message

from Script import script
from utils import admin_check, admin_filter, extract_time, extract_user, safe_delete

logger = logging.getLogger(__name__)

_USER_STATUS_MAP = {
    "recently": enums.UserStatus.RECENTLY,
    "within_week": enums.UserStatus.LAST_WEEK,
    "last_week": enums.UserStatus.LAST_WEEK,
    "within_month": enums.UserStatus.LAST_MONTH,
    "last_month": enums.UserStatus.LAST_MONTH,
    "long_time_ago": enums.UserStatus.LONG_AGO,
    "long_ago": enums.UserStatus.LONG_AGO,
    "offline": enums.UserStatus.OFFLINE,
    "online": enums.UserStatus.ONLINE,
}


def _fmt_user_link(user_id, first_name: str) -> str:
    safe_name = html.escape(str(first_name or "User"))
    if isinstance(user_id, int):
        return f"<a href='tg://user?id={user_id}'>{safe_name}</a>"
    return f"<code>{html.escape(str(user_id))}</code>"


@Client.on_message(filters.command("ban") & filters.group)
async def group_ban_user(client: Client, message: Message):
    if not await admin_check(message):
        return
    user_id, first_name = extract_user(message, arg_index=1)
    if not user_id:
        return await message.reply_text("Reply to a user or pass a user ID / @username.")
    try:
        await message.chat.ban_member(user_id=user_id)
    except Exception as e:
        await message.reply_text(f"❌ <code>{html.escape(str(e))}</code>", parse_mode=enums.ParseMode.HTML)
    else:
        await message.reply_text(
            f"🚫 {_fmt_user_link(user_id, first_name)} has been banned from this group.",
            parse_mode=enums.ParseMode.HTML,
        )


@Client.on_message(filters.command("tban") & filters.group)
async def temp_ban_user(client: Client, message: Message):
    if not await admin_check(message):
        return
    if len(message.command) < 2:
        return await message.reply_text("Usage: Reply with <code>/tban 10m</code> or <code>/tban 1h @user</code>", parse_mode=enums.ParseMode.HTML)

    time_str = message.command[1]
    until_date = extract_time(time_str)
    if until_date is None:
        return await message.reply_text(
            f"❌ Invalid duration <code>{html.escape(time_str)}</code>. Use <code>m</code>, <code>h</code>, or <code>d</code> (e.g. <code>30m</code>, <code>2h</code>, <code>1d</code>).",
            parse_mode=enums.ParseMode.HTML,
        )

    user_id, first_name = extract_user(message, arg_index=2)
    if not user_id:
        return await message.reply_text("Reply to a user or pass a user ID / @username after the duration.")

    try:
        await message.chat.ban_member(user_id=user_id, until_date=until_date)
    except Exception as e:
        await message.reply_text(f"❌ <code>{html.escape(str(e))}</code>", parse_mode=enums.ParseMode.HTML)
    else:
        await message.reply_text(
            f"🚫 {_fmt_user_link(user_id, first_name)} banned for <code>{html.escape(time_str)}</code>.",
            parse_mode=enums.ParseMode.HTML,
        )


@Client.on_message(filters.command("unban") & filters.group)
async def group_unban_user(client: Client, message: Message):
    if not await admin_check(message):
        return
    user_id, first_name = extract_user(message, arg_index=1)
    if not user_id:
        return await message.reply_text("Reply to a user or pass a user ID / @username.")
    try:
        await message.chat.unban_member(user_id=user_id)
    except Exception as e:
        await message.reply_text(f"❌ <code>{html.escape(str(e))}</code>", parse_mode=enums.ParseMode.HTML)
    else:
        await message.reply_text(
            f"✅ {_fmt_user_link(user_id, first_name)} has been unbanned and can rejoin.",
            parse_mode=enums.ParseMode.HTML,
        )


@Client.on_message(filters.command("mute") & filters.group)
async def mute_user(client: Client, message: Message):
    if not await admin_check(message):
        return
    user_id, first_name = extract_user(message, arg_index=1)
    if not user_id:
        return await message.reply_text("Reply to a user or pass a user ID / @username.")
    try:
        await message.chat.restrict_member(user_id=user_id, permissions=ChatPermissions())
    except Exception as e:
        await message.reply_text(f"❌ <code>{html.escape(str(e))}</code>", parse_mode=enums.ParseMode.HTML)
    else:
        await message.reply_text(
            f"🔇 {_fmt_user_link(user_id, first_name)} has been muted.",
            parse_mode=enums.ParseMode.HTML,
        )


@Client.on_message(filters.command("tmute") & filters.group)
async def temp_mute_user(client: Client, message: Message):
    if not await admin_check(message):
        return
    if len(message.command) < 2:
        return await message.reply_text("Usage: Reply with <code>/tmute 10m</code> or <code>/tmute 1h @user</code>", parse_mode=enums.ParseMode.HTML)

    time_str = message.command[1]
    until_date = extract_time(time_str)
    if until_date is None:
        return await message.reply_text(
            f"❌ Invalid duration <code>{html.escape(time_str)}</code>. Use <code>m</code>, <code>h</code>, or <code>d</code> (e.g. <code>30m</code>, <code>2h</code>, <code>1d</code>).",
            parse_mode=enums.ParseMode.HTML,
        )

    user_id, first_name = extract_user(message, arg_index=2)
    if not user_id:
        return await message.reply_text("Reply to a user or pass a user ID / @username after the duration.")

    try:
        await message.chat.restrict_member(user_id=user_id, permissions=ChatPermissions(), until_date=until_date)
    except Exception as e:
        await message.reply_text(f"❌ <code>{html.escape(str(e))}</code>", parse_mode=enums.ParseMode.HTML)
    else:
        await message.reply_text(
            f"🔇 {_fmt_user_link(user_id, first_name)} muted for <code>{html.escape(time_str)}</code>.",
            parse_mode=enums.ParseMode.HTML,
        )


@Client.on_message(filters.command("unmute") & filters.group)
async def unmute_user(client: Client, message: Message):
    if not await admin_check(message):
        return
    user_id, first_name = extract_user(message, arg_index=1)
    if not user_id:
        return await message.reply_text("Reply to a user or pass a user ID / @username.")
    try:
        chat = await client.get_chat(message.chat.id)
        perms = chat.permissions or ChatPermissions(can_send_messages=True)
        await message.chat.restrict_member(user_id=user_id, permissions=perms)
    except Exception as e:
        await message.reply_text(f"❌ <code>{html.escape(str(e))}</code>", parse_mode=enums.ParseMode.HTML)
    else:
        await message.reply_text(
            f"🔊 {_fmt_user_link(user_id, first_name)} has been unmuted.",
            parse_mode=enums.ParseMode.HTML,
        )


@Client.on_message(filters.command("pin") & filters.group & filters.create(admin_filter))
async def pin_message(client: Client, message: Message):
    if not message.reply_to_message:
        return await message.reply_text("Reply to a message to pin it.")
    try:
        await message.reply_to_message.pin()
    except Exception as e:
        await message.reply_text(f"❌ <code>{html.escape(str(e))}</code>", parse_mode=enums.ParseMode.HTML)


@Client.on_message(filters.command("unpin") & filters.group & filters.create(admin_filter))
async def unpin_message(client: Client, message: Message):
    if not message.reply_to_message:
        return await message.reply_text("Reply to a message to unpin it.")
    try:
        await message.reply_to_message.unpin()
    except Exception as e:
        await message.reply_text(f"❌ <code>{html.escape(str(e))}</code>", parse_mode=enums.ParseMode.HTML)


@Client.on_message(filters.command("purge") & filters.channel)
async def channel_purge(client: Client, message: Message):
    """Purge channel posts from replied message up to current command (group purge lives in gm_filter.py)."""
    if not message.reply_to_message:
        return
    status_message = await message.reply_text("🧹 Purging...", quote=True)
    await safe_delete(message)
    count_deleted = 0
    batch = []
    for msg_id in range(message.reply_to_message.id, message.id):
        batch.append(msg_id)
        if len(batch) >= 100:
            try:
                res = await client.delete_messages(chat_id=message.chat.id, message_ids=batch, revoke=True)
                count_deleted += res if isinstance(res, int) else len(batch)
            except FloodWait as e:
                await asyncio.sleep(e.value)
            except Exception as e:
                logger.warning(f"Channel purge error: {e}")
                break
            batch.clear()
    if batch:
        try:
            res = await client.delete_messages(chat_id=message.chat.id, message_ids=batch, revoke=True)
            count_deleted += res if isinstance(res, int) else len(batch)
        except Exception as e:
            logger.warning(f"Channel purge final batch error: {e}")
    try:
        await status_message.edit_text(f"✅ Deleted <code>{count_deleted:,}</code> messages.", parse_mode=enums.ParseMode.HTML)
        asyncio.create_task(safe_delete(status_message, 5))
    except Exception:
        pass


@Client.on_message(filters.group & filters.command("inkick"))
async def inkick(client: Client, message: Message):
    if not await admin_check(message):
        note = await message.reply_text(script.CREATOR_REQUIRED, parse_mode=enums.ParseMode.HTML)
        asyncio.create_task(safe_delete(note, 4))
        return await safe_delete(message)

    target_statuses = {
        _USER_STATUS_MAP[arg.lower()]
        for arg in message.command[1:]
        if arg.lower() in _USER_STATUS_MAP
    }
    if not target_statuses:
        return await message.reply_text(script.INPUT_REQUIRED, parse_mode=enums.ParseMode.HTML)

    sent_message = await message.reply_text(script.START_KICK, parse_mode=enums.ParseMode.HTML)
    await safe_delete(message)
    count = 0
    kick_until = datetime.now(timezone.utc) + timedelta(seconds=45)

    async for member in client.get_chat_members(message.chat.id):
        if not member.user or member.user.is_bot:
            continue
        if member.status in (enums.ChatMemberStatus.ADMINISTRATOR, enums.ChatMemberStatus.OWNER):
            continue
        if member.user.status in target_statuses:
            try:
                await client.ban_chat_member(message.chat.id, member.user.id, until_date=kick_until)
                count += 1
            except (ChatAdminRequired, UserAdminInvalid):
                try:
                    await sent_message.edit_text(script.ADMIN_REQUIRED, parse_mode=enums.ParseMode.HTML)
                except ChatWriteForbidden:
                    pass
                return
            except FloodWait as e:
                await asyncio.sleep(e.value)
            except Exception:
                continue

    try:
        await sent_message.edit_text(script.KICKED.format(count), parse_mode=enums.ParseMode.HTML)
    except ChatWriteForbidden:
        pass


@Client.on_message(filters.group & filters.command("dkick"))
async def dkick(client: Client, message: Message):
    if not await admin_check(message):
        note = await message.reply_text(script.CREATOR_REQUIRED, parse_mode=enums.ParseMode.HTML)
        asyncio.create_task(safe_delete(note, 4))
        return await safe_delete(message)

    sent_message = await message.reply_text(script.START_KICK, parse_mode=enums.ParseMode.HTML)
    await safe_delete(message)
    count = 0
    kick_until = datetime.now(timezone.utc) + timedelta(seconds=45)

    async for member in client.get_chat_members(message.chat.id):
        if not member.user:
            continue
        if member.status in (enums.ChatMemberStatus.ADMINISTRATOR, enums.ChatMemberStatus.OWNER):
            continue
        if member.user.is_deleted:
            try:
                await client.ban_chat_member(message.chat.id, member.user.id, until_date=kick_until)
                count += 1
            except (ChatAdminRequired, UserAdminInvalid):
                try:
                    await sent_message.edit_text(script.ADMIN_REQUIRED, parse_mode=enums.ParseMode.HTML)
                except ChatWriteForbidden:
                    pass
                return
            except FloodWait as e:
                await asyncio.sleep(e.value)
            except Exception:
                continue

    try:
        await sent_message.edit_text(script.DKICK.format(count), parse_mode=enums.ParseMode.HTML)
    except ChatWriteForbidden:
        pass


@Client.on_message((filters.channel | filters.group) & filters.command("instatus"))
async def instatus(client: Client, message: Message):
    if message.chat.type != enums.ChatType.CHANNEL and not await admin_check(message):
        note = await message.reply_text(script.CREATOR_REQUIRED, parse_mode=enums.ParseMode.HTML)
        asyncio.create_task(safe_delete(note, 4))
        return await safe_delete(message)

    sent_message = await message.reply_text("🔁 Processing member statuses...")
    recently = within_week = within_month = long_time_ago = deleted_acc = uncached = bot_cnt = 0

    try:
        async for member in client.get_chat_members(message.chat.id):
            user = member.user
            if not user:
                uncached += 1
            elif user.is_deleted:
                deleted_acc += 1
            elif user.is_bot:
                bot_cnt += 1
            elif user.status == enums.UserStatus.RECENTLY:
                recently += 1
            elif user.status == enums.UserStatus.LAST_WEEK:
                within_week += 1
            elif user.status == enums.UserStatus.LAST_MONTH:
                within_month += 1
            elif user.status == enums.UserStatus.LONG_AGO:
                long_time_ago += 1
            else:
                uncached += 1
    except Exception as e:
        return await sent_message.edit_text(f"❌ <code>{html.escape(str(e))}</code>", parse_mode=enums.ParseMode.HTML)

    safe_title = html.escape(message.chat.title or "Chat")
    await sent_message.edit_text(
        f"<b>📊 {safe_title} — Member Status</b>\n\n"
        f"• Recently: <code>{recently:,}</code>\n"
        f"• Within Week: <code>{within_week:,}</code>\n"
        f"• Within Month: <code>{within_month:,}</code>\n"
        f"• Long Time Ago: <code>{long_time_ago:,}</code>\n\n"
        f"• Deleted Accounts: <code>{deleted_acc:,}</code>\n"
        f"• Bots: <code>{bot_cnt:,}</code>\n"
        f"• Uncached / Other: <code>{uncached:,}</code>",
        parse_mode=enums.ParseMode.HTML,
    )
