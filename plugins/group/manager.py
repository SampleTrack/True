import asyncio
import html
import logging
import os
import time
from datetime import datetime, timedelta, timezone

from pyrogram import Client, enums, filters
from pyrogram.enums import ChatMemberStatus
from pyrogram.errors import (
    ChatAdminRequired,
    ChatWriteForbidden,
    FloodWait,
    MessageDeleteForbidden,
    MessageNotModified,
    MessageTooLong,
    UserAdminInvalid,
)
from pyrogram.types import ChatPermissions, InlineKeyboardButton, InlineKeyboardMarkup, Message

from Script import script
from database.users_chats_db import db, ist_now
from info import ADMINS, LOG_CHANNEL, SUPPORT_CHAT
from utils import (
    STATS_CACHE,
    admin_check,
    admin_filter,
    extract_time,
    extract_user,
    is_chat_admin,
    safe_delete,
    temp,
)

logger = logging.getLogger(__name__)

PURGE_STOP = set()
_MAX_FLOOD_RETRIES = 5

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


async def _bot_can_delete(client: Client, chat_id: int) -> bool:
    try:
        me = await client.get_chat_member(chat_id, temp.ME)
        if me.status == ChatMemberStatus.OWNER:
            return True
        if me.status == ChatMemberStatus.ADMINISTRATOR and me.privileges and me.privileges.can_delete_messages:
            return True
        return False
    except Exception:
        return False


async def _resolve_target_chat(client: Client, raw: str):
    """Resolve numeric chat ID or @username into (chat_obj, None) or (None, error_str)."""
    text = (raw or "").strip()
    if not text:
        return None, "Please provide a chat ID or @username."
    target = int(text) if text.lstrip("-").isdigit() else text
    try:
        chat = await client.get_chat(target)
        return chat, None
    except Exception as e:
        return None, str(e)


async def _delete_ids_safe(client: Client, chat_id: int, ids: list):
    """Delete one batch of message IDs safely. Returns (deleted_count, blocked, fatal_error)."""
    for _ in range(_MAX_FLOOD_RETRIES):
        try:
            res = await client.delete_messages(chat_id=chat_id, message_ids=ids, revoke=True)
            return (res if isinstance(res, int) else len(ids)), False, None
        except FloodWait as e:
            await asyncio.sleep(min(e.value + 1, 300))
        except (ChatAdminRequired, UserAdminInvalid):
            return 0, False, "Bot lacks Delete Messages admin permission."
        except MessageDeleteForbidden:
            return 0, True, None
        except Exception as e:
            logger.debug(f"delete_messages batch error in {chat_id}: {e}")
            return 0, True, None
    return 0, True, None


async def _purge_messages(
    client: Client,
    target_chat_id: int,
    start_id: int,
    end_id: int,
    status_msg,
    label: str = "Chat",
    check_rights: bool = True,
    stop_on_48h: bool = False,
    auto_delete_status: bool = True,
):
    """Delete messages newest->oldest from end_id down to start_id without unhandled errors."""
    if check_rights and not await _bot_can_delete(client, target_chat_id):
        try:
            await status_msg.edit_text(
                f"❌ <b>Cannot purge {html.escape(label)}:</b> I need the <b>Delete Messages</b> admin permission!",
                parse_mode=enums.ParseMode.HTML,
            )
            if auto_delete_status:
                asyncio.create_task(safe_delete(status_msg, 8))
        except Exception:
            pass
        return

    PURGE_STOP.discard(target_chat_id)
    deleted_total = 0
    last_note = None
    consec_blocked = 0
    current_end = end_id
    started_at = time.monotonic()
    last_ui_edit = started_at
    stop_markup = InlineKeyboardMarkup([[InlineKeyboardButton("🛑 Stop", callback_data=f"purge#stop#{target_chat_id}")]])
    same_chat = bool(status_msg and getattr(status_msg, "chat", None) and status_msg.chat.id == target_chat_id)

    while current_end >= start_id:
        if target_chat_id in PURGE_STOP:
            PURGE_STOP.discard(target_chat_id)
            last_note = "Purge stopped by admin."
            break

        batch_start = max(start_id, current_end - 99)
        ids = [mid for mid in range(batch_start, current_end + 1) if not (same_chat and mid == status_msg.id)]
        if ids:
            deleted, blocked, fatal = await _delete_ids_safe(client, target_chat_id, ids)
            if fatal:
                last_note = fatal
                break
            if blocked:
                sub_deleted_total = 0
                sub_fatal = None
                for sub_end in range(current_end, batch_start - 1, -10):
                    if target_chat_id in PURGE_STOP:
                        break
                    sub_ids = [
                        mid for mid in range(max(batch_start, sub_end - 9), sub_end + 1)
                        if not (same_chat and mid == status_msg.id)
                    ]
                    if not sub_ids:
                        continue
                    s_del, _, s_fatal = await _delete_ids_safe(client, target_chat_id, sub_ids)
                    if s_fatal:
                        sub_fatal = s_fatal
                        break
                    sub_deleted_total += s_del
                    await asyncio.sleep(0.05)
                if sub_fatal:
                    last_note = sub_fatal
                    break
                if sub_deleted_total == 0:
                    consec_blocked += 1
                    if stop_on_48h and consec_blocked >= 2:
                        last_note = "Telegram restricts bots from deleting PM messages older than 48 hours."
                        break
                    last_note = "Some protected or >48h-old messages could not be deleted (Telegram restriction)."
                else:
                    consec_blocked = 0
                    deleted_total += sub_deleted_total
            else:
                consec_blocked = 0
                deleted_total += deleted

        current_end = batch_start - 1
        now = time.monotonic()
        if current_end >= start_id and (now - last_ui_edit) >= 4.0:
            last_ui_edit = now
            try:
                await status_msg.edit_text(
                    f"🧹 <b>Purging {html.escape(label)}...</b>\n"
                    f"• Target: <code>{target_chat_id}</code>\n"
                    f"• Deleted: <code>{deleted_total:,}</code>\n"
                    f"• Remaining IDs: <code>{current_end:,}</code>",
                    parse_mode=enums.ParseMode.HTML,
                    reply_markup=stop_markup,
                )
            except (MessageNotModified, FloodWait):
                pass
            except Exception:
                pass
        await asyncio.sleep(0.15)

    elapsed = int(max(0.0, time.monotonic() - started_at))
    header = "🛑 <b>Purge Stopped</b>" if last_note == "Purge stopped by admin." else "✅ <b>Purge Complete</b>"
    summary = (
        f"{header}\n"
        f"• <b>Target:</b> {html.escape(label)} (<code>{target_chat_id}</code>)\n"
        f"• <b>Deleted:</b> <code>{deleted_total:,}</code>\n"
        f"• <b>Scanned IDs:</b> <code>{start_id:,}</code> → <code>{end_id:,}</code>\n"
        f"• <b>Time:</b> <code>{elapsed}s</code>"
    )
    if last_note and last_note != "Purge stopped by admin.":
        summary += f"\nℹ️ <i>{html.escape(last_note)}</i>"
    try:
        await status_msg.edit_text(summary, parse_mode=enums.ParseMode.HTML)
        if auto_delete_status:
            asyncio.create_task(safe_delete(status_msg, 8))
    except Exception:
        pass


# ============================================================
# 1. GROUP JOIN / LIFECYCLE & ADMIN MANAGEMENT
# ============================================================

@Client.on_message(filters.new_chat_members & filters.group)
async def save_group(bot: Client, message: Message):
    new_members = [member.id for member in message.new_chat_members]
    if temp.ME not in new_members:
        return

    if not await db.is_chat_exist(message.chat.id):
        await db.add_chat(message.chat.id, message.chat.title, message.chat.username)
        STATS_CACHE.clear()
        now = ist_now()
        today = now.date()
        try:
            total_members = await bot.get_chat_members_count(message.chat.id)
        except Exception:
            total_members = 0
        total_chats = await db.total_chat_count()
        daily_chats = await db.daily_chats_count(today)
        referrer = message.from_user.mention if message.from_user else "Anonymous"
        if LOG_CHANNEL:
            try:
                await bot.send_message(
                    LOG_CHANNEL,
                    script.LOG_TEXT_G.format(
                        a=html.escape(message.chat.title or "Group"),
                        b=message.chat.id,
                        c=f"@{message.chat.username}" if message.chat.username else "N/A",
                        d=total_members,
                        e=total_chats,
                        f=daily_chats,
                        g=str(today),
                        h=now.strftime("%I:%M:%S %p"),
                        i=referrer,
                        j=temp.U_NAME,
                    ),
                    parse_mode=enums.ParseMode.HTML,
                )
            except Exception:
                pass

    if message.chat.id in temp.BANNED_CHATS:
        sent = await message.reply(
            "<b>CHAT NOT ALLOWED 🚫</b>\nMy admins have restricted me from working here.",
            reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton("Support", url=SUPPORT_CHAT)]]),
            parse_mode=enums.ParseMode.HTML,
        )
        try:
            await sent.pin()
        except Exception:
            pass
        await bot.leave_chat(message.chat.id)


@Client.on_message(filters.command('ginfo') & filters.group)
async def group_info_cmd(client: Client, message: Message):
    if not await admin_check(message):
        return
    chat = message.chat
    try:
        members = await client.get_chat_members_count(chat.id)
    except Exception:
        members = 0
    me = None
    try:
        me = await client.get_chat_member(chat.id, temp.ME)
    except Exception:
        pass
    can_del = "Yes" if me and (me.status == ChatMemberStatus.OWNER or (me.privileges and me.privileges.can_delete_messages)) else "No"
    can_ban = "Yes" if me and (me.status == ChatMemberStatus.OWNER or (me.privileges and me.privileges.can_restrict_members)) else "No"
    db_status = await db.get_chat(chat.id)
    state = "Disabled" if (isinstance(db_status, dict) and db_status.get("is_disabled")) else "Active"
    await message.reply_text(
        "<b>┏━━〔 👥 𝗚𝗥𝗢𝗨𝗣 𝗜𝗡𝗙𝗢 〕━━┓</b>\n"
        f"• <b>Title:</b> <code>{html.escape(chat.title or 'Group')}</code>\n"
        f"• <b>ID:</b> <code>{chat.id}</code>\n"
        f"• <b>Username:</b> {f'@{chat.username}' if chat.username else 'Private'}\n"
        f"• <b>Members:</b> <code>{members:,}</code>\n"
        f"• <b>DB Status:</b> <code>{state}</code>\n"
        f"• <b>Bot Delete / Ban Rights:</b> <code>{can_del}</code> / <code>{can_ban}</code>\n"
        "<b>┗━━━━━━━━━━━━━━━━━━┛</b>",
        parse_mode=enums.ParseMode.HTML,
    )


@Client.on_message(filters.command('leave') & filters.user(ADMINS))
async def leave_a_chat(bot: Client, message: Message):
    if len(message.command) == 1:
        return await message.reply('Give me a chat id')
    chat = int(message.command[1]) if message.command[1].lstrip("-").isdigit() else message.command[1]
    try:
        await bot.send_message(
            chat_id=chat,
            text='<b>Hello! My admin asked me to leave this group. Contact support to re-add me.</b>',
            reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton('Support', url=SUPPORT_CHAT)]]),
            parse_mode=enums.ParseMode.HTML,
        )
        await bot.leave_chat(chat)
        await message.reply(f"Left the chat <code>{chat}</code>", parse_mode=enums.ParseMode.HTML)
    except Exception as e:
        await message.reply(f'Error - {e}')


@Client.on_message(filters.command('disable') & filters.user(ADMINS))
async def disable_chat(bot: Client, message: Message):
    if len(message.command) == 1:
        return await message.reply('Give me a chat id')
    r = message.text.split(None, 2)
    try:
        chat_ = int(r[1])
    except ValueError:
        return await message.reply('Give me a valid chat ID')
    reason = r[2] if len(r) > 2 else "No reason provided"
    cha_t = await db.get_chat(chat_)
    if not cha_t:
        return await message.reply("Chat not found in DB")
    if cha_t['is_disabled']:
        return await message.reply(f"Already disabled: <code>{html.escape(str(cha_t['reason']))}</code>", parse_mode=enums.ParseMode.HTML)
    await db.disable_chat(chat_, reason)
    temp.BANNED_CHATS.add(chat_)
    STATS_CACHE.clear()
    await message.reply('Chat disabled.')
    try:
        await bot.send_message(
            chat_id=chat_,
            text=f'<b>This group has been disabled.</b>\nReason: <code>{html.escape(reason)}</code>',
            reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton('Support', url=SUPPORT_CHAT)]]),
            parse_mode=enums.ParseMode.HTML,
        )
        await bot.leave_chat(chat_)
    except Exception as e:
        await message.reply(f"Error - {e}")


@Client.on_message(filters.command('enable') & filters.user(ADMINS))
async def re_enable_chat(bot: Client, message: Message):
    if len(message.command) == 1:
        return await message.reply('Give me a chat id')
    try:
        chat_ = int(message.command[1])
    except ValueError:
        return await message.reply('Give me a valid chat ID')
    sts = await db.get_chat(chat_)
    if not sts:
        return await message.reply("Chat not found in DB!")
    if not sts.get('is_disabled'):
        return await message.reply('This chat is not disabled.')
    await db.re_enable_chat(chat_)
    temp.BANNED_CHATS.discard(chat_)
    STATS_CACHE.clear()
    await message.reply("Chat re-enabled.")


@Client.on_message(filters.command('invite') & filters.user(ADMINS))
async def gen_invite(bot: Client, message: Message):
    if len(message.command) == 1:
        return await message.reply('Give me a chat id')
    try:
        chat = int(message.command[1])
    except ValueError:
        return await message.reply('Give me a valid chat ID')
    try:
        link = await bot.create_chat_invite_link(chat)
    except ChatAdminRequired:
        return await message.reply("Invite link failed — insufficient rights.")
    except Exception as e:
        return await message.reply(f'Error: {e}')
    await message.reply(f'Invite Link: {link.invite_link}')


@Client.on_message(filters.command('chats') & filters.user(ADMINS))
async def list_chats(bot: Client, message: Message):
    raju = await message.reply('Getting list of chats...')
    chats = await db.get_all_chats()
    out = "<b>Chats Saved In DB:</b>\n\n"
    plain_lines = ["Chats Saved In DB:\n"]
    async for chat in chats:
        cid = chat.get('id')
        title = html.escape(str(chat.get('title', 'Unknown')))
        dis_tag = " (Disabled)" if chat.get('chat_status', {}).get('is_disabled') else ""
        out += f"<b>Title:</b> <code>{title}</code> | <b>ID:</b> <code>{cid}</code>{dis_tag}\n"
        plain_lines.append(f"{chat.get('title', 'Unknown')} [{cid}]{dis_tag}\n")
    try:
        await raju.edit_text(out, parse_mode=enums.ParseMode.HTML)
    except MessageTooLong:
        path = 'chats.txt'
        try:
            with open(path, 'w+', encoding='utf-8') as outfile:
                outfile.writelines(plain_lines)
            await message.reply_document(path, caption="List Of Chats")
        finally:
            if os.path.exists(path):
                os.remove(path)


# ============================================================
# 2. PURGE SUITE (/purge, /purgechat, /purgepm, /purgechannel)
# ============================================================

@Client.on_message(filters.command("purge") & filters.group)
async def purge_group_command(client: Client, message: Message):
    if not await admin_check(message):
        return await safe_delete(message)
    if not await _bot_can_delete(client, message.chat.id):
        err = await message.reply_text("❌ I need the <b>Delete Messages</b> admin permission!", parse_mode=enums.ParseMode.HTML)
        asyncio.create_task(safe_delete(err, 8))
        return
    start_id = message.reply_to_message.id if message.reply_to_message else 1
    end_id = message.id
    status_msg = await message.reply_text(
        f"🧹 <b>Purging group messages</b> (<code>{start_id:,}</code> → <code>{end_id:,}</code>)...",
        parse_mode=enums.ParseMode.HTML,
        reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton("🛑 Stop", callback_data=f"purge#stop#{message.chat.id}")]]),
    )
    await _purge_messages(
        client,
        target_chat_id=message.chat.id,
        start_id=start_id,
        end_id=end_id,
        status_msg=status_msg,
        label=message.chat.title or "Group",
        check_rights=False,
        stop_on_48h=(message.chat.type == enums.ChatType.GROUP),
        auto_delete_status=True,
    )


@Client.on_message(filters.command("purgechat") & filters.private & filters.user(ADMINS))
async def purge_chat_pm_command(client: Client, message: Message):
    if len(message.command) < 2:
        return await message.reply_text(
            "<b>🧹 Remote Chat Purge</b>\nUsage: <code>/purgechat &lt;chat_id|@username&gt;</code>\n"
            "<i>Deletes all messages from day 1 to latest where the bot has admin Delete Messages rights.</i>",
            parse_mode=enums.ParseMode.HTML,
        )
    chat, err = await _resolve_target_chat(client, message.command[1])
    if err or not chat:
        return await message.reply_text(f"❌ Could not access chat: <code>{html.escape(err or 'Not found')}</code>", parse_mode=enums.ParseMode.HTML)
    if chat.type == enums.ChatType.PRIVATE:
        return await message.reply_text("ℹ️ Use <code>/purgepm</code> to purge bot PM messages.", parse_mode=enums.ParseMode.HTML)

    target_chat_id = chat.id
    if not await _bot_can_delete(client, target_chat_id):
        return await message.reply_text(f"❌ I need <b>Delete Messages</b> admin rights in <code>{target_chat_id}</code>!", parse_mode=enums.ParseMode.HTML)
    try:
        probe = await client.send_message(target_chat_id, "🧹")
        latest_id = probe.id
        await safe_delete(probe)
    except Exception as e:
        return await message.reply_text(f"❌ Could not determine latest message ID: <code>{html.escape(str(e))}</code>", parse_mode=enums.ParseMode.HTML)

    label = chat.title or str(target_chat_id)
    status_msg = await message.reply_text(
        f"🧹 <b>Purging {html.escape(label)}</b> (<code>1</code> → <code>{latest_id:,}</code>)...",
        parse_mode=enums.ParseMode.HTML,
        reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton("🛑 Stop", callback_data=f"purge#stop#{target_chat_id}")]]),
    )
    await _purge_messages(
        client,
        target_chat_id=target_chat_id,
        start_id=1,
        end_id=latest_id,
        status_msg=status_msg,
        label=label,
        check_rights=False,
        stop_on_48h=(chat.type == enums.ChatType.GROUP),
        auto_delete_status=False,
    )


@Client.on_message(filters.command("purgepm") & filters.private & filters.user(ADMINS))
async def purge_pm_command(client: Client, message: Message):
    start_id = message.reply_to_message.id if message.reply_to_message else 1
    end_id = message.id
    status_msg = await message.reply_text(
        f"🧹 <b>Purging bot PM</b> (<code>{start_id:,}</code> → <code>{end_id:,}</code>)...\n"
        "<i>Note: Telegram only lets bots delete PM messages up to 48 hours old.</i>",
        parse_mode=enums.ParseMode.HTML,
        reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton("🛑 Stop", callback_data=f"purge#stop#{message.chat.id}")]]),
    )
    await _purge_messages(
        client,
        target_chat_id=message.chat.id,
        start_id=start_id,
        end_id=end_id,
        status_msg=status_msg,
        label="Bot PM",
        check_rights=False,
        stop_on_48h=True,
        auto_delete_status=False,
    )


@Client.on_message(filters.command("purgechannel") & filters.channel)
async def purge_channel_inline_command(client: Client, message: Message):
    start_id = message.reply_to_message.id if message.reply_to_message else 1
    end_id = message.id
    status_msg = await message.reply_text(
        f"🧹 <b>Purging channel</b> (<code>{start_id:,}</code> → <code>{end_id:,}</code>)...",
        parse_mode=enums.ParseMode.HTML,
        reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton("🛑 Stop", callback_data=f"purge#stop#{message.chat.id}")]]),
    )
    await _purge_messages(
        client,
        target_chat_id=message.chat.id,
        start_id=start_id,
        end_id=end_id,
        status_msg=status_msg,
        label=message.chat.title or "Channel",
        check_rights=True,
        stop_on_48h=False,
        auto_delete_status=True,
    )


@Client.on_message(filters.command("purgechannel") & filters.private & filters.user(ADMINS))
async def purge_channel_pm_command(client: Client, message: Message):
    if len(message.command) < 2:
        return await message.reply_text(
            "<b>🧹 Channel Purge</b>\n"
            "• Send <code>/purgechannel</code> directly in the channel, OR\n"
            "• Send <code>/purgechannel &lt;channel_id|@username&gt;</code> here in bot PM.",
            parse_mode=enums.ParseMode.HTML,
        )
    chat, err = await _resolve_target_chat(client, message.command[1])
    if err or not chat:
        return await message.reply_text(f"❌ Could not access channel: <code>{html.escape(err or 'Not found')}</code>", parse_mode=enums.ParseMode.HTML)
    if chat.type != enums.ChatType.CHANNEL:
        return await message.reply_text("ℹ️ That is not a channel — use <code>/purgechat</code> for groups.", parse_mode=enums.ParseMode.HTML)

    target_chat_id = chat.id
    if not await _bot_can_delete(client, target_chat_id):
        return await message.reply_text(f"❌ I need <b>Delete Messages</b> admin rights in <code>{target_chat_id}</code>!", parse_mode=enums.ParseMode.HTML)
    try:
        probe = await client.send_message(target_chat_id, "🧹")
        latest_id = probe.id
        await safe_delete(probe)
    except Exception as e:
        return await message.reply_text(f"❌ Could not determine latest message ID: <code>{html.escape(str(e))}</code>", parse_mode=enums.ParseMode.HTML)

    label = chat.title or str(target_chat_id)
    status_msg = await message.reply_text(
        f"🧹 <b>Purging {html.escape(label)}</b> (<code>1</code> → <code>{latest_id:,}</code>)...",
        parse_mode=enums.ParseMode.HTML,
        reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton("🛑 Stop", callback_data=f"purge#stop#{target_chat_id}")]]),
    )
    await _purge_messages(
        client,
        target_chat_id=target_chat_id,
        start_id=1,
        end_id=latest_id,
        status_msg=status_msg,
        label=label,
        check_rights=False,
        stop_on_48h=False,
        auto_delete_status=False,
    )


@Client.on_callback_query(filters.regex(r"^purge#stop#"))
async def purge_stop_callback(client: Client, query):
    chat_type = query.message.chat.type if query.message and query.message.chat else None
    if chat_type == enums.ChatType.PRIVATE:
        if not query.from_user or query.from_user.id not in ADMINS:
            return await query.answer("Admins only!", show_alert=True)
    elif chat_type != enums.ChatType.CHANNEL:
        if not query.from_user or not await is_chat_admin(client, query.message.chat.id, query.from_user.id):
            return await query.answer("Admins only!", show_alert=True)
    elif query.from_user and query.from_user.id not in ADMINS and not await is_chat_admin(client, query.message.chat.id, query.from_user.id):
        return await query.answer("Admins only!", show_alert=True)

    try:
        target_id = int(query.data.split("#", 2)[2])
    except (IndexError, ValueError):
        return await query.answer()
    PURGE_STOP.add(target_id)
    await query.answer("Stopping purge...")


# ============================================================
# 3. MODERATION (/ban, /tban, /unban, /mute, /tmute, /unmute, /pin, /unpin, /inkick, /dkick, /instatus)
# ============================================================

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
        await message.reply_text(f"🚫 {_fmt_user_link(user_id, first_name)} has been banned from this group.", parse_mode=enums.ParseMode.HTML)


@Client.on_message(filters.command("tban") & filters.group)
async def temp_ban_user(client: Client, message: Message):
    if not await admin_check(message):
        return
    if len(message.command) < 2:
        return await message.reply_text("Usage: Reply with <code>/tban 10m</code> or <code>/tban 1h @user</code>", parse_mode=enums.ParseMode.HTML)
    time_str = message.command[1]
    until_date = extract_time(time_str)
    if until_date is None:
        return await message.reply_text(f"❌ Invalid duration <code>{html.escape(time_str)}</code>. Use <code>m</code>, <code>h</code>, or <code>d</code>.", parse_mode=enums.ParseMode.HTML)
    user_id, first_name = extract_user(message, arg_index=2)
    if not user_id:
        return await message.reply_text("Reply to a user or pass a user ID / @username after duration.")
    try:
        await message.chat.ban_member(user_id=user_id, until_date=until_date)
    except Exception as e:
        await message.reply_text(f"❌ <code>{html.escape(str(e))}</code>", parse_mode=enums.ParseMode.HTML)
    else:
        await message.reply_text(f"🚫 {_fmt_user_link(user_id, first_name)} banned for <code>{html.escape(time_str)}</code>.", parse_mode=enums.ParseMode.HTML)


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
        await message.reply_text(f"✅ {_fmt_user_link(user_id, first_name)} has been unbanned.", parse_mode=enums.ParseMode.HTML)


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
        await message.reply_text(f"🔇 {_fmt_user_link(user_id, first_name)} has been muted.", parse_mode=enums.ParseMode.HTML)


@Client.on_message(filters.command("tmute") & filters.group)
async def temp_mute_user(client: Client, message: Message):
    if not await admin_check(message):
        return
    if len(message.command) < 2:
        return await message.reply_text("Usage: Reply with <code>/tmute 10m</code> or <code>/tmute 1h @user</code>", parse_mode=enums.ParseMode.HTML)
    time_str = message.command[1]
    until_date = extract_time(time_str)
    if until_date is None:
        return await message.reply_text(f"❌ Invalid duration <code>{html.escape(time_str)}</code>. Use <code>m</code>, <code>h</code>, or <code>d</code>.", parse_mode=enums.ParseMode.HTML)
    user_id, first_name = extract_user(message, arg_index=2)
    if not user_id:
        return await message.reply_text("Reply to a user or pass a user ID / @username after duration.")
    try:
        await message.chat.restrict_member(user_id=user_id, permissions=ChatPermissions(), until_date=until_date)
    except Exception as e:
        await message.reply_text(f"❌ <code>{html.escape(str(e))}</code>", parse_mode=enums.ParseMode.HTML)
    else:
        await message.reply_text(f"🔇 {_fmt_user_link(user_id, first_name)} muted for <code>{html.escape(time_str)}</code>.", parse_mode=enums.ParseMode.HTML)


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
        await message.reply_text(f"🔊 {_fmt_user_link(user_id, first_name)} has been unmuted.", parse_mode=enums.ParseMode.HTML)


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


@Client.on_message(filters.group & filters.command("inkick"))
async def inkick(client: Client, message: Message):
    if not await admin_check(message):
        note = await message.reply_text(script.CREATOR_REQUIRED, parse_mode=enums.ParseMode.HTML)
        asyncio.create_task(safe_delete(note, 4))
        return await safe_delete(message)
    target_statuses = {_USER_STATUS_MAP[arg.lower()] for arg in message.command[1:] if arg.lower() in _USER_STATUS_MAP}
    if not target_statuses:
        return await message.reply_text(script.INPUT_REQUIRED, parse_mode=enums.ParseMode.HTML)
    sent_message = await message.reply_text(script.START_KICK, parse_mode=enums.ParseMode.HTML)
    await safe_delete(message)
    count = 0
    kick_until = datetime.now(timezone.utc) + timedelta(seconds=45)
    async for member in client.get_chat_members(message.chat.id):
        if not member.user or member.user.is_bot or member.status in (ChatMemberStatus.ADMINISTRATOR, ChatMemberStatus.OWNER):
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
        if not member.user or member.status in (ChatMemberStatus.ADMINISTRATOR, ChatMemberStatus.OWNER):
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
