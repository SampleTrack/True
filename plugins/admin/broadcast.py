import asyncio
import html
import logging
import time
import uuid

from pyrogram import Client, enums, filters
from pyrogram.errors import FloodWait, InputUserDeactivated, MessageNotModified, PeerIdInvalid, UserIsBlocked
from pyrogram.types import InlineKeyboardButton, InlineKeyboardMarkup

from database.users_chats_db import db
from info import ADMINS
from utils import STATS_CACHE, TTLCache, temp

logger = logging.getLogger(__name__)

lock = asyncio.Lock()
MAX_FLOOD_RETRIES = 3
BROADCAST_CONCURRENCY = 12
PENDING_BROADCASTS = TTLCache(maxsize=100, ttl=900)

_MODE_LABELS = {
    "active": "⚡ Active Only",
    "all": "🔄 Full Retry (All)",
    "blocked": "🔓 Blocked Only",
}


def _progress_bar(done: int, total: int, width: int = 10) -> str:
    if total <= 0:
        return "░" * width + " 0%"
    ratio = min(1.0, max(0.0, done / total))
    filled = int(round(ratio * width))
    return f"{'▓' * filled}{'░' * (width - filled)} {ratio * 100:.0f}%"


def _describe_message(msg) -> str:
    if getattr(msg, "photo", None):
        return "Photo"
    if getattr(msg, "video", None):
        return "Video"
    if getattr(msg, "document", None):
        return "Document"
    if getattr(msg, "audio", None):
        return "Audio"
    if getattr(msg, "animation", None):
        return "GIF / Animation"
    if getattr(msg, "sticker", None):
        return "Sticker"
    if getattr(msg, "text", None):
        return "Text"
    return "Media"


def _format_user_progress(
    mode: str,
    pin: bool,
    stats: dict,
    total_users: int,
    start_time: float,
    finished: bool = False,
    cancelled: bool = False,
) -> str:
    elapsed = max(0.1, time.time() - start_time)
    done = stats["done"]
    speed = done / elapsed if elapsed > 0 else 0.0
    remaining = max(0, total_users - done)
    eta = get_readable_time(remaining / speed) if (speed > 0 and remaining > 0) else "0s"
    duration = get_readable_time(elapsed)
    mode_label = _MODE_LABELS.get(mode, mode)
    pin_tag = " · 📌 Pin" if pin else ""

    if cancelled:
        header = "🛑 <b>User Broadcast · Cancelled</b>"
    elif finished:
        header = "✓ <b>User Broadcast · Complete</b>"
    else:
        header = "⏳ <b>User Broadcast · Live</b>"

    rec_str = f" (Recovered: <code>{stats['recovered']:,}</code>)" if (stats["recovered"] > 0 or mode in ("all", "blocked")) else ""
    bar = _progress_bar(done, total_users)
    body = (
        f"{header}\n\n"
        f"<blockquote>• <b>Target:</b> <code>{html.escape(mode_label)}</code>{pin_tag}\n"
        f"• <b>Progress:</b> <code>{bar}</code> (<code>{done:,}</code> / <code>{total_users:,}</code>)\n"
        f"• <b>Delivered:</b> <code>{stats['success']:,}</code>{rec_str}\n"
        f"• <b>Blocked:</b> <code>{stats['blocked']:,}</code> · <b>Deleted (Pruned):</b> <code>{stats['deleted']:,}</code>\n"
        f"• <b>Failed:</b> <code>{stats['failed']:,}</code> · <b>Speed:</b> <code>{speed:.1f}/s</code>\n"
        f"• <b>{'Duration' if (finished or cancelled) else 'Elapsed / ETA'}:</b> "
        f"<code>{duration if (finished or cancelled) else f'{duration} · ETA {eta}'}</code></blockquote>"
    )
    if (finished or cancelled) and stats["blocked"] > 0:
        body += (
            "\n\n<i>ℹ️ Users listed as <b>Blocked</b> actively block this bot on Telegram's server — "
            "they remain saved in DB and will automatically recover if they unblock or press /start.</i>"
        )
    return body


@Client.on_callback_query(filters.regex(r'^broadcast_cancel') & filters.user(ADMINS))
async def broadcast_cancel(bot, query):
    parts = query.data.split("#", 1)
    if len(parts) != 2:
        return await query.answer()
    ident = parts[1]
    if ident == 'users':
        temp.USERS_CANCEL = True
        await _safe_edit(query.message, "🛑 <b>Stopping user broadcast...</b> Finishing active batch.")
    elif ident == 'groups':
        temp.GROUPS_CANCEL = True
        await _safe_edit(query.message, "🛑 <b>Stopping group broadcast...</b> Finishing active batch.")
    await query.answer("Cancellation requested.")


async def _safe_edit(message, text, reply_markup=None):
    try:
        await message.edit(text, parse_mode=enums.ParseMode.HTML, reply_markup=reply_markup, disable_web_page_preview=True)
    except MessageNotModified:
        pass
    except FloodWait as e:
        await asyncio.sleep(e.value)
        try:
            await message.edit(text, parse_mode=enums.ParseMode.HTML, reply_markup=reply_markup, disable_web_page_preview=True)
        except Exception:
            pass
    except Exception:
        pass


@Client.on_message(
    filters.command(["broadcast", "pinbroadcast", "grp_broadcast", "pin_grp_broadcast"])
    & filters.user(ADMINS)
    & ~filters.reply
)
async def broadcast_missing_reply(bot, message):
    cmd = message.command[0].lower()
    await message.reply_text(
        f"ℹ️ <b>Reply to a message first</b> with <code>/{cmd}</code> to start.",
        parse_mode=enums.ParseMode.HTML,
        quote=True,
    )


@Client.on_message(filters.command(["broadcast", "pinbroadcast"]) & filters.user(ADMINS) & filters.reply)
async def users_broadcast(bot, message):
    if lock.locked():
        return await message.reply('⏳ A broadcast is currently in progress. Please wait until it finishes.')

    pin = message.command[0].lower() == 'pinbroadcast'
    b_msg = message.reply_to_message
    total_users, active_users, blocked_users = await db.get_broadcast_user_counts()
    if total_users == 0:
        return await message.reply('📭 No users found in database.')

    bid = uuid.uuid4().hex[:8]
    PENDING_BROADCASTS[bid] = {
        "admin_id": message.from_user.id if message.from_user else 0,
        "chat_id": message.chat.id,
        "msg_id": b_msg.id,
        "b_msg": b_msg,
        "pin": pin,
    }

    rows = [
        [InlineKeyboardButton(f"⚡ Active Only ({active_users:,})", callback_data=f"bcast#active#{bid}")],
        [InlineKeyboardButton(f"🔄 Full Retry · All ({total_users:,})", callback_data=f"bcast#all#{bid}")],
    ]
    if blocked_users > 0:
        rows.append([InlineKeyboardButton(f"🔓 Retry Blocked Only ({blocked_users:,})", callback_data=f"bcast#blocked#{bid}")])
    rows.append([InlineKeyboardButton("✕ Cancel", callback_data=f"bcast#cancel#{bid}")])

    msg_kind = _describe_message(b_msg)
    await message.reply_text(
        "<b>📢 Configure User Broadcast</b>\n\n"
        f"<blockquote>• <b>Payload:</b> <code>{msg_kind}</code> · <b>Pin in PM:</b> <code>{'ON' if pin else 'OFF'}</code>\n"
        f"• <b>Total Users:</b> <code>{total_users:,}</code>\n"
        f"• <b>Active Reachable:</b> <code>{active_users:,}</code>\n"
        f"• <b>Previously Blocked:</b> <code>{blocked_users:,}</code></blockquote>\n\n"
        "<i>• <b>Active Only</b> skips known-blocked users for maximum speed.\n"
        "• <b>Full Retry</b> tries every saved user ID to reach unblocked or chat-deleted users &amp; tracks recoveries live.</i>",
        parse_mode=enums.ParseMode.HTML,
        reply_markup=InlineKeyboardMarkup(rows),
        quote=True,
    )


@Client.on_callback_query(filters.regex(r"^bcast#") & filters.user(ADMINS))
async def broadcast_mode_callback(bot, query):
    parts = query.data.split("#", 2)
    if len(parts) != 3:
        return await query.answer()
    _, mode, bid = parts

    if mode == "cancel":
        PENDING_BROADCASTS.pop(bid, None)
        await _safe_edit(query.message, "✕ <b>Broadcast Cancelled</b> — No messages were sent.")
        return await query.answer("Cancelled.")

    if mode not in ("active", "all", "blocked"):
        return await query.answer("Unknown broadcast mode.", show_alert=True)

    if lock.locked():
        return await query.answer("⏳ Another broadcast is already running!", show_alert=True)

    job = PENDING_BROADCASTS.pop(bid, None)
    if not job:
        await _safe_edit(query.message, "⏱ <b>Broadcast Confirmation Expired</b> — Reply to your message and run <code>/broadcast</code> again.")
        return await query.answer("Confirmation expired.", show_alert=True)

    await query.answer("Starting broadcast...")
    await _run_users_broadcast(query.message, job["b_msg"], mode=mode, pin=job["pin"])


async def _run_users_broadcast(status_msg, b_msg, mode: str = "all", pin: bool = False):
    start_time = time.time()
    stats = {"done": 0, "success": 0, "recovered": 0, "blocked": 0, "deleted": 0, "failed": 0}
    sem = asyncio.Semaphore(BROADCAST_CONCURRENCY)
    cancel_markup = InlineKeyboardMarkup([[InlineKeyboardButton('🛑 Cancel Broadcast', callback_data='broadcast_cancel#users')]])

    batch_block_ids = []
    batch_unblock_ids = []
    batch_delete_ids = []

    async def _flush_db_updates():
        if batch_block_ids:
            ids = list(batch_block_ids)
            batch_block_ids.clear()
            await db.mark_users_blocked(ids, blocked=True)
        if batch_unblock_ids:
            ids = list(batch_unblock_ids)
            batch_unblock_ids.clear()
            await db.mark_users_blocked(ids, blocked=False)
        if batch_delete_ids:
            ids = list(batch_delete_ids)
            batch_delete_ids.clear()
            await db.delete_users_bulk(ids)

    async def _send_one(uid: int, was_blocked: bool):
        if temp.USERS_CANCEL:
            return
        async with sem:
            if temp.USERS_CANCEL:
                return
            sts = await broadcast_messages(uid, b_msg, pin)
            if sts == "Success":
                stats["success"] += 1
                if was_blocked:
                    stats["recovered"] += 1
                    batch_unblock_ids.append(uid)
            elif sts == "Blocked":
                stats["blocked"] += 1
                if not was_blocked:
                    batch_block_ids.append(uid)
            elif sts == "Deleted":
                stats["deleted"] += 1
                batch_delete_ids.append(uid)
            else:
                stats["failed"] += 1
            stats["done"] += 1

    async with lock:
        temp.USERS_CANCEL = False
        total_all, active_cnt, blocked_cnt = await db.get_broadcast_user_counts()
        if mode == "active":
            target_total = active_cnt
        elif mode == "blocked":
            target_total = blocked_cnt
        else:
            target_total = total_all

        if target_total <= 0:
            return await _safe_edit(status_msg, "📭 <b>No users match this broadcast target.</b>")

        await _safe_edit(
            status_msg,
            _format_user_progress(mode, pin, stats, target_total, start_time),
            reply_markup=cancel_markup,
        )

        last_edit = time.monotonic()
        users = await db.get_users_for_broadcast(mode)
        try:
            batch = []
            async for user in users:
                if temp.USERS_CANCEL:
                    break
                uid = user.get('id')
                if not isinstance(uid, int):
                    continue
                was_blocked = bool(user.get('is_blocked', False))
                batch.append(_send_one(uid, was_blocked))
                if len(batch) >= 40:
                    await asyncio.gather(*batch)
                    batch.clear()
                    await _flush_db_updates()
                    now_m = time.monotonic()
                    if (now_m - last_edit) >= 2.5:
                        last_edit = now_m
                        await _safe_edit(
                            status_msg,
                            _format_user_progress(mode, pin, stats, target_total, start_time),
                            reply_markup=cancel_markup,
                        )
            if batch and not temp.USERS_CANCEL:
                await asyncio.gather(*batch)
            await _flush_db_updates()

            if stats["deleted"] > 0 or stats["recovered"] > 0:
                STATS_CACHE.clear()
            await _safe_edit(
                status_msg,
                _format_user_progress(
                    mode,
                    pin,
                    stats,
                    target_total,
                    start_time,
                    finished=not temp.USERS_CANCEL,
                    cancelled=bool(temp.USERS_CANCEL),
                ),
            )
        finally:
            temp.USERS_CANCEL = False


@Client.on_message(filters.command(["grp_broadcast", "pin_grp_broadcast"]) & filters.user(ADMINS) & filters.reply)
async def groups_broadcast(bot, message):
    if lock.locked():
        return await message.reply('⏳ A broadcast is currently in progress. Please wait until it finishes.')

    pin = message.command[0].lower() == 'pin_grp_broadcast'
    b_msg = message.reply_to_message
    b_sts = await message.reply_text(text='📢 Starting group broadcast...')
    start_time = time.time()
    stats = {"done": 0, "success": 0, "failed": 0}
    sem = asyncio.Semaphore(BROADCAST_CONCURRENCY)
    btn = InlineKeyboardMarkup([[InlineKeyboardButton('🛑 Cancel Broadcast', callback_data='broadcast_cancel#groups')]])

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
        chats = await db.get_chats_for_broadcast()
        total_chats = await db.total_chat_count()
        last_edit = time.monotonic()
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
                    now_m = time.monotonic()
                    if (now_m - last_edit) >= 2.5:
                        last_edit = now_m
                        elapsed = max(0.1, time.time() - start_time)
                        speed = stats["done"] / elapsed
                        eta = get_readable_time((total_chats - stats["done"]) / speed) if speed > 0 and stats["done"] < total_chats else "0s"
                        await _safe_edit(
                            b_sts,
                            "⏳ <b>Group Broadcast · Live</b>\n\n"
                            f"<blockquote>• <b>Progress:</b> <code>{_progress_bar(stats['done'], total_chats)}</code> (<code>{stats['done']:,}</code> / <code>{total_chats:,}</code>)\n"
                            f"• <b>Delivered:</b> <code>{stats['success']:,}</code> · <b>Failed:</b> <code>{stats['failed']:,}</code>\n"
                            f"• <b>Speed:</b> <code>{speed:.1f}/s</code> · <b>Elapsed:</b> <code>{get_readable_time(elapsed)}</code> · <b>ETA:</b> <code>{eta}</code></blockquote>",
                            reply_markup=btn,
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
                try:
                    await m.pin(both_sides=True)
                except Exception:
                    pass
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
