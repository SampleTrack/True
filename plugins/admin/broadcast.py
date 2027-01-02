import asyncio
import time

from pyrogram import Client, enums, filters
from pyrogram.errors import FloodWait, InputUserDeactivated, MessageNotModified, PeerIdInvalid, UserIsBlocked
from pyrogram.types import InlineKeyboardButton, InlineKeyboardMarkup

from database.users_chats_db import db
from info import ADMINS
from utils import STATS_CACHE, temp

lock = asyncio.Lock()
MAX_FLOOD_RETRIES = 3
BROADCAST_CONCURRENCY = 12


@Client.on_callback_query(filters.regex(r'^broadcast_cancel') & filters.user(ADMINS))
async def broadcast_cancel(bot, query):
    parts = query.data.split("#", 1)
    if len(parts) != 2:
        return await query.answer()
    ident = parts[1]
    if ident == 'users':
        await query.message.edit("Trying to cancel users broadcasting...")
        temp.USERS_CANCEL = True
    elif ident == 'groups':
        await query.message.edit("Trying to cancel groups broadcasting...")
        temp.GROUPS_CANCEL = True
    await query.answer()


async def _safe_edit(message, text, reply_markup=None):
    try:
        await message.edit(text, parse_mode=enums.ParseMode.HTML, reply_markup=reply_markup)
    except MessageNotModified:
        pass
    except FloodWait as e:
        await asyncio.sleep(e.value)
        try:
            await message.edit(text, parse_mode=enums.ParseMode.HTML, reply_markup=reply_markup)
        except Exception:
            pass
    except Exception:
        pass


@Client.on_message(filters.command(["broadcast", "pinbroadcast"]) & filters.user(ADMINS) & filters.reply)
async def users_broadcast(bot, message):
    if lock.locked():
        return await message.reply('Currently broadcasting is in progress. Please wait until it is completed.')

    pin = message.command[0] == 'pinbroadcast'
    b_msg = message.reply_to_message
    b_sts = await message.reply_text(text='📢 Starting user broadcast...')
    start_time = time.time()
    stats = {"done": 0, "success": 0, "blocked": 0, "deleted": 0, "failed": 0}
    sem = asyncio.Semaphore(BROADCAST_CONCURRENCY)
    btn = [[InlineKeyboardButton('🛑 Cancel Broadcast', callback_data='broadcast_cancel#users')]]

    async def _send_one(uid: int):
        if temp.USERS_CANCEL:
            return
        async with sem:
            if temp.USERS_CANCEL:
                return
            sts = await broadcast_messages(uid, b_msg, pin)
            if sts == "Success":
                stats["success"] += 1
            elif sts == "Blocked":
                stats["blocked"] += 1
            elif sts == "Deleted":
                stats["deleted"] += 1
                await db.delete_user(uid)
            else:
                stats["failed"] += 1
            stats["done"] += 1

    async with lock:
        temp.USERS_CANCEL = False
        users = await db.get_all_users()
        total_users = await db.total_users_count()
        try:
            batch = []
            async for user in users:
                if temp.USERS_CANCEL:
                    break
                uid = user.get('id')
                if not isinstance(uid, int):
                    continue
                batch.append(_send_one(uid))
                if len(batch) >= 50:
                    await asyncio.gather(*batch)
                    batch.clear()
                    await _safe_edit(
                        b_sts,
                        "<b>⏳ User Broadcast in Progress</b>\n\n"
                        f"<blockquote>• <b>Progress:</b> <code>{stats['done']:,}</code> / <code>{total_users:,}</code>\n"
                        f"• <b>Delivered:</b> <code>{stats['success']:,}</code> · <b>Blocked:</b> <code>{stats['blocked']:,}</code>\n"
                        f"• <b>Pruned:</b> <code>{stats['deleted']:,}</code> · <b>Failed:</b> <code>{stats['failed']:,}</code></blockquote>",
                        reply_markup=InlineKeyboardMarkup(btn),
                    )
            if batch and not temp.USERS_CANCEL:
                await asyncio.gather(*batch)

            if stats["deleted"] > 0:
                STATS_CACHE.clear()
            time_taken = get_readable_time(time.time() - start_time)
            header = "🛑 <b>User Broadcast · Cancelled</b>" if temp.USERS_CANCEL else "✓ <b>User Broadcast · Complete</b>"
            await _safe_edit(
                b_sts,
                f"{header}\n\n"
                f"<blockquote>• <b>Duration:</b> <code>{time_taken}</code>\n"
                f"• <b>Processed:</b> <code>{stats['done']:,}</code> / <code>{total_users:,}</code>\n"
                f"• <b>Delivered:</b> <code>{stats['success']:,}</code> · <b>Blocked:</b> <code>{stats['blocked']:,}</code>\n"
                f"• <b>Pruned:</b> <code>{stats['deleted']:,}</code> · <b>Failed:</b> <code>{stats['failed']:,}</code></blockquote>",
            )
        finally:
            temp.USERS_CANCEL = False


@Client.on_message(filters.command(["grp_broadcast", "pin_grp_broadcast"]) & filters.user(ADMINS) & filters.reply)
async def groups_broadcast(bot, message):
    if lock.locked():
        return await message.reply('Currently broadcasting is in progress. Please wait until it is completed.')

    pin = message.command[0] == 'pin_grp_broadcast'
    b_msg = message.reply_to_message
    b_sts = await message.reply_text(text='📢 Starting group broadcast...')
    start_time = time.time()
    stats = {"done": 0, "success": 0, "failed": 0}
    sem = asyncio.Semaphore(BROADCAST_CONCURRENCY)
    btn = [[InlineKeyboardButton('🛑 Cancel Broadcast', callback_data='broadcast_cancel#groups')]]

    async def _send_group(cid: int):
        if temp.GROUPS_CANCEL:
            return
        async with sem:
            if temp.GROUPS_CANCEL:
                return
            sts = await groups_broadcast_messages(cid, b_msg, pin)
            if sts == "Success":
                stats["success"] += 1
            else:
                stats["failed"] += 1
            stats["done"] += 1

    async with lock:
        temp.GROUPS_CANCEL = False
        chats = await db.get_all_chats()
        total_chats = await db.total_chat_count()
        try:
            batch = []
            async for chat in chats:
                if temp.GROUPS_CANCEL:
                    break
                cid = chat.get('id')
                if not isinstance(cid, int):
                    continue
                batch.append(_send_group(cid))
                if len(batch) >= 30:
                    await asyncio.gather(*batch)
                    batch.clear()
                    await _safe_edit(
                        b_sts,
                        "<b>⏳ Group Broadcast in Progress</b>\n\n"
                        f"<blockquote>• <b>Progress:</b> <code>{stats['done']:,}</code> / <code>{total_chats:,}</code>\n"
                        f"• <b>Delivered:</b> <code>{stats['success']:,}</code> · <b>Failed:</b> <code>{stats['failed']:,}</code></blockquote>",
                        reply_markup=InlineKeyboardMarkup(btn),
                    )
            if batch and not temp.GROUPS_CANCEL:
                await asyncio.gather(*batch)

            time_taken = get_readable_time(time.time() - start_time)
            header = "🛑 <b>Group Broadcast · Cancelled</b>" if temp.GROUPS_CANCEL else "✓ <b>Group Broadcast · Complete</b>"
            await _safe_edit(
                b_sts,
                f"{header}\n\n"
                f"<blockquote>• <b>Duration:</b> <code>{time_taken}</code>\n"
                f"• <b>Processed:</b> <code>{stats['done']:,}</code> / <code>{total_chats:,}</code>\n"
                f"• <b>Delivered:</b> <code>{stats['success']:,}</code> · <b>Failed:</b> <code>{stats['failed']:,}</code></blockquote>",
            )
        finally:
            temp.GROUPS_CANCEL = False


async def broadcast_messages(user_id, message, pin):
    for _ in range(MAX_FLOOD_RETRIES):
        try:
            m = await message.copy(chat_id=user_id)
            if pin:
                await m.pin(both_sides=True)
            return "Success"
        except FloodWait as e:
            await asyncio.sleep(e.value)
        except InputUserDeactivated:
            return "Deleted"
        except (UserIsBlocked, PeerIdInvalid):
            return "Blocked"
        except Exception:
            return "Error"
    return "Error"


async def groups_broadcast_messages(chat_id, message, pin):
    for _ in range(MAX_FLOOD_RETRIES):
        try:
            k = await message.copy(chat_id=chat_id)
            if pin:
                try:
                    await k.pin()
                except Exception:
                    pass
            return "Success"
        except FloodWait as e:
            await asyncio.sleep(e.value)
        except Exception:
            return "Error"
    return "Error"


def get_readable_time(seconds):
    periods = [('d', 86400), ('h', 3600), ('m', 60), ('s', 1)]
    result = ''
    for period_name, period_seconds in periods:
        if seconds >= period_seconds:
            period_value, seconds = divmod(seconds, period_seconds)
            result += f'{int(period_value)}{period_name}'
    return result or '0s'
