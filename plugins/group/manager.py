import asyncio
import html
import logging
import os
import re
import time
import uuid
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
    RPCError,
    UserAdminInvalid,
)
from pyrogram.types import ChatPermissions, InlineKeyboardButton, InlineKeyboardMarkup, Message

from Script import script
from database.users_chats_db import db, ist_now
from info import ADMINS, LOG_CHANNEL, SUPPORT_CHAT
from utils import (
    STATS_CACHE,
    TTLCache,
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
ACTIVE_PURGES = set()
PENDING_PURGES = TTLCache(maxsize=100, ttl=600)
_MAX_FLOOD_RETRIES = 5
_TG_CHAT_LINK_RE = re.compile(
    r"^https?://(?:t\.me|telegram\.me|telegram\.dog)/(?:(c)/(\d+)|([a-zA-Z0-9_]{4,}))(?:/(\d+))?/?$",
    re.IGNORECASE,
)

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


def _parse_purge_arg(raw: str):
    """Parse numeric ID, @username, or t.me link into (chat_ref, optional_msg_id)."""
    text = (raw or "").strip()
    if not text:
        return None, None
    m = _TG_CHAT_LINK_RE.match(text)
    if m:
        is_priv, priv_id, username, msg_id = m.groups()
        chat_ref = int(f"-100{priv_id}") if (is_priv and priv_id) else username
        return chat_ref, (int(msg_id) if msg_id else None)
    if text.lstrip("-").isdigit():
        return int(text), None
    return text, None


async def _resolve_target_chat(client: Client, raw: str):
    """Resolve chat reference into (chat_obj, optional_msg_id, error_str)."""
    chat_ref, link_msg_id = _parse_purge_arg(raw)
    if chat_ref is None:
        return None, None, "Please provide a chat ID, @username, or t.me link."
    try:
        chat = await client.get_chat(chat_ref)
        return chat, link_msg_id, None
    except Exception as e:
        return None, None, str(e)


async def _fetch_group_admin_ids(client: Client, chat_id: int, chat_type) -> set:
    """Collect real group admin & owner IDs (always excluding bot ID so bot clutter is cleanable)."""
    admins = {uid for uid in ADMINS if isinstance(uid, int)}
    if chat_type in (enums.ChatType.GROUP, enums.ChatType.SUPERGROUP):
        try:
            async for member in client.get_chat_members(chat_id, filter=enums.ChatMembersFilter.ADMINISTRATORS):
                if member.user and not member.user.is_bot:
                    admins.add(member.user.id)
        except Exception as e:
            logger.debug(f"Could not fetch group admins for {chat_id}: {e}")
    admins.discard(temp.ME)
    return admins


def _msg_is_protected(
    msg,
    target_chat_id: int,
    chat_type,
    admin_ids: set,
    pinned_id: int,
    safe_mode: bool,
    keep_msg_ids: set,
) -> bool:
    """Return True if a message must NOT be deleted."""
    if msg.id in keep_msg_ids:
        return True
    if not safe_mode:
        return False
    if getattr(msg, "pinned", False) or (pinned_id and msg.id == pinned_id):
        return True
    if chat_type in (enums.ChatType.GROUP, enums.ChatType.SUPERGROUP):
        if msg.from_user:
            return msg.from_user.id in admin_ids
        sender_chat = getattr(msg, "sender_chat", None)
        return bool(sender_chat and sender_chat.id == target_chat_id)
    if chat_type == enums.ChatType.PRIVATE:
        return bool(msg.from_user and msg.from_user.id != temp.ME)
    # Channels only have channel posts, so Safe Mode preserves pinned posts only.
    return False


def _utc_dt(dt):
    if dt is None:
        return None
    return dt.replace(tzinfo=timezone.utc) if dt.tzinfo is None else dt.astimezone(timezone.utc)


async def _get_messages_safe(client: Client, chat_id: int, ids: list, status_msg=None, stop_markup=None):
    """Fetch up to 200 messages safely, handling FloodWait cleanly. Returns (msgs_list, fatal_error)."""
    for _ in range(_MAX_FLOOD_RETRIES):
        try:
            res = await client.get_messages(chat_id, ids)
            if res is None:
                return [], None
            return (res if isinstance(res, list) else [res]), None
        except FloodWait as e:
            if status_msg and e.value >= 10:
                try:
                    await status_msg.edit_text(
                        f"⏳ <b>Telegram Safe Pause</b>\nWaiting <code>{e.value}s</code> to avoid flood limits...",
                        parse_mode=enums.ParseMode.HTML,
                        reply_markup=stop_markup,
                    )
                except Exception:
                    pass
            await asyncio.sleep(min(e.value + 1, 300))
        except (ChatAdminRequired, UserAdminInvalid) as e:
            return [], f"Permission error while reading messages: {e}"
        except RPCError as e:
            return [], str(e)
        except Exception as e:
            return [], str(e)
    return [], "Repeated Telegram FloodWait while reading messages."


async def _delete_ids_safe(client: Client, chat_id: int, ids: list, status_msg=None, stop_markup=None):
    """Actually delete verified IDs and return (deleted_count, need_split, error_text, fatal)."""
    for _ in range(_MAX_FLOOD_RETRIES):
        try:
            res = await client.delete_messages(chat_id=chat_id, message_ids=ids, revoke=True)
            if isinstance(res, bool):
                if res:
                    return len(ids), False, None, False
                return 0, True, "Telegram refused deleting some messages (protected or >48h limit).", False
            if isinstance(res, int):
                if res > 0:
                    return min(res, len(ids)), False, None, False
                return 0, True, "Telegram deleted 0 messages in batch (protected or >48h limit).", False
            return len(ids), False, None, False
        except FloodWait as e:
            if status_msg and e.value >= 10:
                try:
                    await status_msg.edit_text(
                        f"⏳ <b>Telegram Safe Pause</b>\nWaiting <code>{e.value}s</code> to avoid flood limits...",
                        parse_mode=enums.ParseMode.HTML,
                        reply_markup=stop_markup,
                    )
                except Exception:
                    pass
            await asyncio.sleep(min(e.value + 1, 300))
        except (ChatAdminRequired, UserAdminInvalid) as e:
            return 0, False, f"Missing Delete Messages permission: {e}", True
        except MessageDeleteForbidden as e:
            return 0, True, f"Telegram blocked deletion (protected or >48h old): {e}", False
        except RPCError as e:
            return 0, True, str(e), False
        except Exception as e:
            return 0, True, str(e), False
    return 0, False, "Repeated Telegram FloodWait while deleting messages.", False


async def _collect_live_preview(
    client: Client,
    target_chat_id: int,
    chat_type,
    start_id: int,
    end_id: int,
    admin_ids: set,
    pinned_id: int,
    keep_msg_ids: set,
):
    """Scan up to the latest 600 IDs to show real live counts on the Confirm Card."""
    sample_start = max(start_id, end_id - 599)
    total_span = max(0, end_id - start_id + 1)
    cutoff_48h = datetime.now(timezone.utc) - timedelta(hours=47, minutes=50)
    is_global_seq = chat_type in (enums.ChatType.PRIVATE, enums.ChatType.GROUP)

    found = 0
    protected = 0
    deletable = 0
    older_48h = 0

    cur_end = end_id
    while cur_end >= sample_start:
        cur_start = max(sample_start, cur_end - 199)
        chunk_ids = list(range(cur_start, cur_end + 1))
        msgs, err = await _get_messages_safe(client, target_chat_id, chunk_ids)
        if err:
            return {"error": err, "total_span": total_span}
        for m in msgs:
            if not m or getattr(m, "empty", False):
                continue
            if is_global_seq and getattr(getattr(m, "chat", None), "id", None) != target_chat_id:
                continue
            if m.id in keep_msg_ids:
                continue
            found += 1
            m_dt = _utc_dt(getattr(m, "date", None))
            if is_global_seq and m_dt and m_dt < cutoff_48h:
                older_48h += 1
            elif _msg_is_protected(m, target_chat_id, chat_type, admin_ids, pinned_id, True, keep_msg_ids):
                protected += 1
            else:
                deletable += 1
        cur_end = cur_start - 1

    return {
        "error": None,
        "total_span": total_span,
        "checked_span": max(0, end_id - sample_start + 1),
        "exact": sample_start == start_id,
        "found": found,
        "protected": protected,
        "deletable": deletable,
        "older_48h": older_48h,
    }


async def _run_safe_purge(
    client: Client,
    job: dict,
    safe_mode: bool,
    status_msg,
):
    """Scan Day 1 -> Now newest->oldest in Safe Mode, actually deleting verified IDs or reporting real errors."""
    target_chat_id = job["target_chat_id"]
    chat_type = job["chat_type"]
    label = job["label"]
    start_id = job["start_id"]
    end_id = job["end_id"]
    admin_ids = job["admin_ids"]
    pinned_id = job["pinned_id"]
    same_chat = job["same_chat"]
    is_global_seq = chat_type in (enums.ChatType.PRIVATE, enums.ChatType.GROUP)
    mode_label = "🛡 Safe Purge" if safe_mode else "💥 Full Purge"

    if chat_type != enums.ChatType.PRIVATE and not await _bot_can_delete(client, target_chat_id):
        try:
            await status_msg.edit_text(
                f"❌ <b>Purge Error ({html.escape(label)}):</b> Bot no longer has <b>Delete Messages</b> admin permission!",
                parse_mode=enums.ParseMode.HTML,
            )
        except Exception:
            pass
        return

    ACTIVE_PURGES.add(target_chat_id)
    PURGE_STOP.discard(target_chat_id)

    keep_ids = {status_msg.id} if same_chat else set()
    cutoff_48h = datetime.now(timezone.utc) - timedelta(hours=47, minutes=50)
    total_span = max(1, end_id - start_id + 1)
    scanned_ids = 0
    found_total = 0
    deleted_total = 0
    skipped_total = 0
    older_48h_total = 0
    failed_total = 0
    last_error = None
    stopped_by_user = False
    consec_older_global = 0
    started_at = time.monotonic()
    last_ui_edit = started_at
    stop_markup = InlineKeyboardMarkup([[InlineKeyboardButton("🛑 Stop Purge", callback_data=f"purge#stop#{target_chat_id}")]])

    current_end = end_id
    try:
        while current_end >= start_id:
            if target_chat_id in PURGE_STOP:
                PURGE_STOP.discard(target_chat_id)
                stopped_by_user = True
                break

            batch_start = max(start_id, current_end - 199)
            chunk_ids = list(range(batch_start, current_end + 1))
            msgs, read_err = await _get_messages_safe(
                client, target_chat_id, chunk_ids, status_msg=status_msg, stop_markup=stop_markup
            )
            if read_err:
                last_error = read_err
                break

            scanned_ids += len(chunk_ids)
            to_delete = []
            max_global_dt = None

            for m in msgs:
                if not m or getattr(m, "empty", False):
                    continue
                m_dt = _utc_dt(getattr(m, "date", None))
                if m_dt and (max_global_dt is None or m_dt > max_global_dt):
                    max_global_dt = m_dt

                if is_global_seq and getattr(getattr(m, "chat", None), "id", None) != target_chat_id:
                    continue
                if m.id in keep_ids:
                    continue

                found_total += 1
                if is_global_seq and m_dt and m_dt < cutoff_48h:
                    older_48h_total += 1
                    continue
                if _msg_is_protected(m, target_chat_id, chat_type, admin_ids, pinned_id, safe_mode, keep_ids):
                    skipped_total += 1
                    continue
                to_delete.append(m.id)

            if is_global_seq and max_global_dt and max_global_dt < cutoff_48h:
                consec_older_global += 1
                if consec_older_global >= 2:
                    last_error = "Reached Telegram's 48-hour deletion limit for PM/basic groups (older messages cannot be deleted by bots)."
                    break
            else:
                consec_older_global = 0

            # Actually delete verified IDs in safe sub-batches of <=100
            fatal_err = None
            for i in range(0, len(to_delete), 100):
                if target_chat_id in PURGE_STOP:
                    stopped_by_user = True
                    break
                del_batch = to_delete[i : i + 100]
                del_cnt, need_split, err_txt, is_fatal = await _delete_ids_safe(
                    client, target_chat_id, del_batch, status_msg=status_msg, stop_markup=stop_markup
                )
                if is_fatal:
                    fatal_err = err_txt
                    failed_total += len(del_batch)
                    break
                if need_split and len(del_batch) > 1:
                    # Fallback to 10-ID sub-batches so 1 protected/48h message never blocks the other 99
                    for j in range(0, len(del_batch), 10):
                        sub = del_batch[j : j + 10]
                        s_cnt, _, s_err, s_fatal = await _delete_ids_safe(
                            client, target_chat_id, sub, status_msg=status_msg, stop_markup=stop_markup
                        )
                        if s_fatal:
                            fatal_err = s_err
                            failed_total += len(sub)
                            break
                        if s_cnt > 0:
                            deleted_total += s_cnt
                        else:
                            failed_total += len(sub)
                            if s_err:
                                last_error = s_err
                        await asyncio.sleep(0.08)
                    if fatal_err:
                        break
                else:
                    if del_cnt > 0:
                        deleted_total += del_cnt
                    else:
                        failed_total += len(del_batch)
                        if err_txt:
                            last_error = err_txt
                await asyncio.sleep(0.2)

            if fatal_err:
                last_error = fatal_err
                break
            if stopped_by_user:
                PURGE_STOP.discard(target_chat_id)
                break

            current_end = batch_start - 1
            now = time.monotonic()
            if current_end >= start_id and (now - last_ui_edit) >= 3.5:
                last_ui_edit = now
                pct = min(99, int((scanned_ids / total_span) * 100))
                try:
                    await status_msg.edit_text(
                        f"🧹 <b>{mode_label} Running ({pct}%)</b>\n"
                        f"• <b>Target:</b> {html.escape(label)} (<code>{target_chat_id}</code>)\n"
                        f"• <b>Actually Deleted:</b> <code>{deleted_total:,}</code>\n"
                        f"• <b>Admin/Pinned Skipped:</b> <code>{skipped_total:,}</code>\n"
                        f"• <b>Errors / Blocked:</b> <code>{failed_total + older_48h_total:,}</code>\n"
                        f"• <b>Remaining IDs:</b> <code>{current_end:,}</code>",
                        parse_mode=enums.ParseMode.HTML,
                        reply_markup=stop_markup,
                    )
                except (MessageNotModified, FloodWait):
                    pass
                except Exception:
                    pass
            await asyncio.sleep(0.2)
    finally:
        ACTIVE_PURGES.discard(target_chat_id)
        PURGE_STOP.discard(target_chat_id)

    elapsed = int(max(0.0, time.monotonic() - started_at))
    if stopped_by_user:
        header = f"🛑 {mode_label} Stopped"
    elif last_error or failed_total > 0:
        header = f"⚠️ {mode_label} Finished With Notices" if deleted_total > 0 else f"❌ {mode_label} Failed"
    else:
        header = f"✅ {mode_label} Complete"

    lines = [
        f"<b>┏━━〔 {header} 〕━━┓</b>",
        f"• <b>Target:</b> {html.escape(label)} (<code>{target_chat_id}</code>)",
        f"• <b>Range Scanned:</b> <code>{start_id:,}</code> → <code>{end_id:,}</code>",
        f"• <b>Real Messages Found:</b> <code>{found_total:,}</code>",
        f"• <b>Actually Deleted:</b> <code>{deleted_total:,}</code>",
        f"• <b>Admin / Pinned Kept:</b> <code>{skipped_total:,}</code>",
    ]
    if older_48h_total:
        lines.append(f"• <b>Skipped (&gt;48h Telegram Limit):</b> <code>{older_48h_total:,}</code>")
    if failed_total:
        lines.append(f"• <b>Failed / Blocked:</b> <code>{failed_total:,}</code>")
    lines.append(f"• <b>Duration:</b> <code>{elapsed}s</code>")
    if last_error:
        lines.append(f"• <b>Telegram Error/Notice:</b> <code>{html.escape(last_error)}</code>")
    lines.append("<b>┗━━━━━━━━━━━━━━━━━━┛</b>")

    try:
        await status_msg.edit_text("\n".join(lines), parse_mode=enums.ParseMode.HTML)
        # Keep reports with errors visible; only auto-clean clean in-chat group/channel summaries after 15s
        if same_chat and chat_type != enums.ChatType.PRIVATE and failed_total == 0 and not last_error:
            asyncio.create_task(safe_delete(status_msg, 15))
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
# 2. UNIFIED SAFE PURGE (/purge for PM, Groups & Channels)
# ============================================================

@Client.on_message(filters.command("purge"))
async def purge_command(client: Client, message: Message):
    """Single safe-mode purge command for PM, Groups, and Channels (Day 1 -> Now)."""
    if not message or not message.chat:
        return
    chat_type = message.chat.type
    initiator_id = message.from_user.id if message.from_user else None

    # 1. Permission check for caller
    if chat_type == enums.ChatType.PRIVATE:
        if not initiator_id or initiator_id not in ADMINS:
            return await message.reply_text("❌ <b>Admins only!</b>", parse_mode=enums.ParseMode.HTML)
    elif chat_type in (enums.ChatType.GROUP, enums.ChatType.SUPERGROUP):
        if not await admin_check(message):
            return await safe_delete(message)
    elif chat_type != enums.ChatType.CHANNEL:
        return

    # 2. Resolve target chat & range
    if chat_type == enums.ChatType.PRIVATE and len(message.command) > 1:
        raw_arg = message.command[1]
        chat_obj, link_msg_id, resolve_err = await _resolve_target_chat(client, raw_arg)
        if resolve_err or not chat_obj:
            return await message.reply_text(
                f"❌ <b>Could not access chat:</b> <code>{html.escape(resolve_err or 'Not found')}</code>",
                parse_mode=enums.ParseMode.HTML,
            )
        target_chat_id = chat_obj.id
        target_type = chat_obj.type
        label = chat_obj.title or chat_obj.first_name or str(target_chat_id)
        pinned_id = getattr(getattr(chat_obj, "pinned_message", None), "id", None)
        same_chat = (target_chat_id == message.chat.id)
        start_id = 1
        explicit_end = None
        if len(message.command) > 2 and message.command[2].isdigit():
            explicit_end = max(1, int(message.command[2]))
        elif link_msg_id:
            explicit_end = max(1, int(link_msg_id))
    else:
        chat_obj = message.chat
        target_chat_id = message.chat.id
        target_type = chat_type
        label = "Bot PM" if chat_type == enums.ChatType.PRIVATE else (message.chat.title or str(target_chat_id))
        try:
            full_chat = await client.get_chat(target_chat_id)
            pinned_id = getattr(getattr(full_chat, "pinned_message", None), "id", None)
        except Exception:
            pinned_id = None
        same_chat = True
        start_id = message.reply_to_message.id if message.reply_to_message else 1
        explicit_end = message.id

    if target_chat_id in ACTIVE_PURGES:
        return await message.reply_text(
            f"⚠️ A <code>/purge</code> is already running for <code>{target_chat_id}</code>.",
            parse_mode=enums.ParseMode.HTML,
        )

    # 3. Verify bot Delete Messages permission (groups/supergroups/channels)
    if target_type != enums.ChatType.PRIVATE:
        if not await _bot_can_delete(client, target_chat_id):
            err_msg = await message.reply_text(
                f"❌ <b>Cannot purge {html.escape(label)}:</b> I need the <b>Delete Messages</b> admin permission!",
                parse_mode=enums.ParseMode.HTML,
            )
            if same_chat:
                asyncio.create_task(safe_delete(err_msg, 10))
            return

    # 4. Determine latest message ID for remote targets
    if explicit_end is None:
        try:
            probe = await client.send_message(target_chat_id, "🧹")
            explicit_end = probe.id
            await safe_delete(probe)
        except Exception as e:
            return await message.reply_text(
                f"❌ <b>Cannot probe latest message in {html.escape(label)}:</b> <code>{html.escape(str(e))}</code>\n\n"
                f"<i>Tip: Pass a channel post link or last message ID like <code>/purge {target_chat_id} 5000</code>, "
                "or run <code>/purge</code> directly inside that chat.</i>",
                parse_mode=enums.ParseMode.HTML,
            )
    end_id = explicit_end

    # 5. Live scan & show Confirm Card with real live data
    status_msg = await message.reply_text("🔍 <b>Scanning live chat data...</b>", parse_mode=enums.ParseMode.HTML)
    admin_ids = await _fetch_group_admin_ids(client, target_chat_id, target_type)
    if target_type == enums.ChatType.PRIVATE and initiator_id:
        admin_ids.add(initiator_id)

    try:
        members_cnt = await client.get_chat_members_count(target_chat_id) if target_type != enums.ChatType.PRIVATE else None
    except Exception:
        members_cnt = None

    keep_preview_ids = {status_msg.id} if same_chat else set()
    preview = await _collect_live_preview(
        client,
        target_chat_id=target_chat_id,
        chat_type=target_type,
        start_id=start_id,
        end_id=end_id,
        admin_ids=admin_ids,
        pinned_id=pinned_id,
        keep_msg_ids=keep_preview_ids,
    )
    if preview.get("error"):
        return await status_msg.edit_text(
            f"❌ <b>Live Scan Failed:</b> <code>{html.escape(preview['error'])}</code>",
            parse_mode=enums.ParseMode.HTML,
        )

    token = uuid.uuid4().hex[:8]
    PENDING_PURGES[token] = {
        "target_chat_id": target_chat_id,
        "chat_type": target_type,
        "label": label,
        "start_id": start_id,
        "end_id": end_id,
        "initiator_id": initiator_id,
        "admin_ids": admin_ids,
        "pinned_id": pinned_id,
        "same_chat": same_chat,
    }

    type_label = getattr(target_type, "name", str(target_type))
    window_label = "Full Range" if preview["exact"] else f"Latest {preview['checked_span']:,} IDs"
    lines = [
        "<b>┏━━〔 ⚠️ 𝗖𝗢𝗡𝗙𝗜𝗥𝗠 𝗦𝗔𝗙𝗘 𝗣𝗨𝗥𝗚𝗘 〕━━┓</b>",
        f"• <b>Target:</b> {html.escape(label)} (<code>{target_chat_id}</code>)",
        f"• <b>Chat Type:</b> <code>{html.escape(type_label)}</code>"
        + (f" · <b>Members:</b> <code>{members_cnt:,}</code>" if members_cnt is not None else ""),
        f"• <b>Bot Delete Rights:</b> <code>{'✅ Yes' if target_type != enums.ChatType.PRIVATE else 'PM Owner'}</code>",
        f"• <b>ID Range:</b> <code>{start_id:,}</code> → <code>{end_id:,}</code> (<code>{preview['total_span']:,}</code> IDs)",
    ]
    if target_type in (enums.ChatType.GROUP, enums.ChatType.SUPERGROUP):
        lines.append(f"• <b>Protected Admins:</b> <code>{len(admin_ids):,}</code>")
    lines.extend([
        "",
        f"<b>📊 Live Data ({window_label}):</b>",
        f"• <b>Existing Messages:</b> <code>{preview['found']:,}</code>",
        f"• <b>Protected (Admin/Pinned):</b> <code>{preview['protected']:,}</code>",
        f"• <b>Deletable (Safe Mode):</b> <code>{preview['deletable']:,}</code>",
    ])
    if preview["older_48h"]:
        lines.append(f"• <b>Locked (&gt;48h Telegram Limit):</b> <code>{preview['older_48h']:,}</code>")
    lines.append("<b>┗━━━━━━━━━━━━━━━━━━┛</b>")
    lines.append(f"<i>Tap a button below to scan &amp; delete across <code>{start_id:,}</code> → <code>{end_id:,}</code>.</i>")

    if target_type == enums.ChatType.PRIVATE:
        safe_btn = "🛡 Confirm Safe Purge (Keep Admin Texts)"
        all_btn = "💥 Purge All PM (48h Limit)"
    elif target_type == enums.ChatType.CHANNEL:
        safe_btn = "🛡 Confirm Safe Purge (Keep Pinned)"
        all_btn = "💥 Purge All Channel Posts"
    else:
        safe_btn = "🛡 Confirm Safe Purge (Skip Admins)"
        all_btn = "💥 Purge All Msgs (Incl. Admins)"

    btn = InlineKeyboardMarkup([
        [InlineKeyboardButton(safe_btn, callback_data=f"purge#safe#{token}")],
        [InlineKeyboardButton(all_btn, callback_data=f"purge#all#{token}")],
        [InlineKeyboardButton("❌ Cancel", callback_data=f"purge#cancel#{token}")],
    ])
    await status_msg.edit_text("\n".join(lines), parse_mode=enums.ParseMode.HTML, reply_markup=btn)


@Client.on_callback_query(filters.regex(r"^purge#"))
async def purge_callback(client: Client, query):
    parts = query.data.split("#", 2)
    if len(parts) != 3:
        return await query.answer()
    _, action, payload = parts

    if action == "stop":
        try:
            target_id = int(payload)
        except ValueError:
            return await query.answer()
        chat_type = query.message.chat.type if query.message and query.message.chat else None
        if chat_type == enums.ChatType.PRIVATE:
            if not query.from_user or query.from_user.id not in ADMINS:
                return await query.answer("Admins only!", show_alert=True)
        elif not query.from_user or (
            query.from_user.id not in ADMINS and not await is_chat_admin(client, target_id, query.from_user.id)
        ):
            return await query.answer("Admins only!", show_alert=True)
        PURGE_STOP.add(target_id)
        return await query.answer("Stopping safely...")

    if action == "cancel":
        job = PENDING_PURGES.pop(payload, None)
        if job and query.from_user and query.from_user.id not in ADMINS and query.from_user.id != job.get("initiator_id"):
            if not await is_chat_admin(client, job["target_chat_id"], query.from_user.id):
                PENDING_PURGES[payload] = job
                return await query.answer("Admins only!", show_alert=True)
        await safe_delete(query.message)
        return await query.answer("Purge cancelled.")

    if action not in ("safe", "all"):
        return await query.answer()

    job = PENDING_PURGES.pop(payload, None)
    if not job:
        return await query.answer("Confirmation expired. Run /purge again.", show_alert=True)

    uid = query.from_user.id if query.from_user else None
    authorized = False
    if uid and (uid in ADMINS or uid == job.get("initiator_id")):
        authorized = True
    elif uid and job["chat_type"] != enums.ChatType.PRIVATE:
        authorized = await is_chat_admin(client, job["target_chat_id"], uid)

    if not authorized:
        PENDING_PURGES[payload] = job
        return await query.answer("Admins only!", show_alert=True)

    if job["target_chat_id"] in ACTIVE_PURGES:
        return await query.answer("A purge is already running in this chat!", show_alert=True)

    safe_mode = (action == "safe")
    ACTIVE_PURGES.add(job["target_chat_id"])
    try:
        await query.answer("Starting purge...")
        await query.message.edit_text(
            f"🧹 <b>Starting {'🛡 Safe Purge' if safe_mode else '💥 Full Purge'}...</b>\n"
            f"• <b>Target:</b> {html.escape(job['label'])} (<code>{job['target_chat_id']}</code>)\n"
            f"• <b>Range:</b> <code>{job['start_id']:,}</code> → <code>{job['end_id']:,}</code>",
            parse_mode=enums.ParseMode.HTML,
            reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton("🛑 Stop Purge", callback_data=f"purge#stop#{job['target_chat_id']}")]]),
        )
        asyncio.create_task(_run_safe_purge(client, job, safe_mode, query.message))
    except Exception:
        ACTIVE_PURGES.discard(job["target_chat_id"])
        raise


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
