import asyncio
import html
import logging
import random
import time
from typing import Optional

from pyrogram import Client, enums, filters
from pyrogram.errors import FloodWait, MessageNotModified, PeerIdInvalid, UserIsBlocked
from pyrogram.types import InlineKeyboardButton, InlineKeyboardMarkup

from database.users_chats_db import db, ist_now
from info import ADMINS, LOG_CHANNEL
from utils import (
    build_admin_settings_markup,
    build_admin_settings_text,
    get_bot_setting,
    get_size,
    refresh_bot_settings,
    safe_delete,
    set_bot_setting,
    temp,
)

logger = logging.getLogger(__name__)

PM_PURGE_STOP = set()
_PENDING_FILES = []
_NOTIFY_EVENT: Optional[asyncio.Event] = None
_PROMO_TASK: Optional[asyncio.Task] = None
_NOTIFY_TASK: Optional[asyncio.Task] = None

_MORNING_MSGS = [
    "☀️ Good Morning everyone! Which movie is on your watchlist today? Just type the name here!",
    "🌅 Rise & shine! Need a morning comedy or action movie? Drop the title below 🎬",
    "☕ Good Morning! Fresh day, fresh movies — type any movie or series name to get it instantly!",
]
_AFTERNOON_MSGS = [
    "🌤 Good Afternoon! Taking a break? Search any movie or web series right here 🍿",
    "🎬 Afternoon vibes! Looking for something thrilling to watch? Type the movie name!",
]
_EVENING_MSGS = [
    "🌆 Good Evening! Ready for tonight's movie? Drop any title here and grab it in seconds 🍿",
    "✨ Evening time = Movie time! What are we watching tonight? Type the name below 🎥",
]
_NIGHT_MSGS = [
    "🌙 Good Night! Planning a late-night watch? Type the movie name before you sleep 🎬",
    "🌌 Late night cinema! Need a thriller, horror, or classic? Just drop the name here 🍿",
]
_DIALOGUES = [
    "🎬 \"Picture abhi baaki hai mere dost!\" — Drop any movie name to search!",
    "🔥 \"Pushpa... Pushpa Raj, main jhukega nahi!\" — Need South, Bollywood, or Hollywood? Type it here!",
    "⚡ \"Mogambo khush hua!\" — Search any old classic or latest release right here 🎥",
    "🌟 \"All izz well!\" — Can't find a movie? Just type its name and let me fetch it for you 🍿",
    "🎥 \"Why so serious?\" — Grab your favorite superhero & action movies instantly!",
    "💫 \"Har team mein sirf ek hi gunda ho sakta hai...\" — What are you watching today? Type the name!",
]


async def _pick_promo_message() -> str:
    custom = await db.get_promo_texts()
    hour = ist_now().hour
    if 5 <= hour < 12:
        time_pool = _MORNING_MSGS
    elif 12 <= hour < 17:
        time_pool = _AFTERNOON_MSGS
    elif 17 <= hour < 21:
        time_pool = _EVENING_MSGS
    else:
        time_pool = _NIGHT_MSGS

    pool = list(time_pool) + list(_DIALOGUES) + list(custom)
    return random.choice(pool)


async def _send_copy_to_admin_log(client: Client, text: str, reply_markup=None):
    """Send a copy of the exact notification/promo message to LOG_CHANNEL (or first admin)."""
    target = LOG_CHANNEL or (ADMINS[0] if ADMINS else None)
    if not target:
        return
    try:
        await client.send_message(
            chat_id=target,
            text=text,
            parse_mode=enums.ParseMode.HTML,
            reply_markup=reply_markup,
            disable_web_page_preview=True,
        )
    except Exception as e:
        logger.debug(f"Could not send admin copy: {e}")


async def send_promo_cycle(client: Client) -> int:
    """Send one human-like promo/greeting message to a random sample of active groups."""
    text = await _pick_promo_message()
    markup = (
        InlineKeyboardMarkup([[InlineKeyboardButton("🔍 Search Movies", switch_inline_query_current_chat=" ")]])
        if get_bot_setting('INLINE_PUBLIC', True)
        else None
    )
    _, group_ids = await db.get_random_active_targets(user_limit=0, group_limit=5)
    sent = 0
    for gid in group_ids:
        try:
            await client.send_message(
                chat_id=gid,
                text=text,
                parse_mode=enums.ParseMode.HTML,
                reply_markup=markup,
            )
            sent += 1
        except FloodWait as e:
            await asyncio.sleep(e.value)
        except Exception:
            continue
        await asyncio.sleep(0.5)

    await db.set_last_promo_at(time.time())
    await _send_copy_to_admin_log(client, f"📢 <b>Auto-Promo Sent ({sent} groups):</b>\n\n{text}", reply_markup=markup)
    return sent


def queue_new_file_notify(file_name: str, file_size: int, file_id: str):
    """Queue a newly indexed file for batched, flood-safe random notification."""
    if not get_bot_setting('NEW_FILE_NOTIFY', False):
        return
    _PENDING_FILES.append((file_name, file_size, file_id))
    if _NOTIFY_EVENT is not None:
        _NOTIFY_EVENT.set()


async def _notify_worker(client: Client):
    global _NOTIFY_EVENT
    _NOTIFY_EVENT = asyncio.Event()
    while True:
        try:
            await _NOTIFY_EVENT.wait()
            await asyncio.sleep(20)
            _NOTIFY_EVENT.clear()

            if not _PENDING_FILES or not get_bot_setting('NEW_FILE_NOTIFY', False):
                _PENDING_FILES.clear()
                continue
            if get_bot_setting('MAINTENANCE_MODE', False):
                _PENDING_FILES.clear()
                continue

            batch = list(_PENDING_FILES)
            _PENDING_FILES.clear()

            latest_name, latest_size, latest_id = batch[-1]
            safe_name = html.escape(str(latest_name))
            extra = len(batch) - 1
            extra_line = f"\n➕ <i>+{extra} more file(s) just added!</i>" if extra > 0 else ""

            msg_text = (
                "🆕 <b>New File Added!</b>\n\n"
                f"📂 <b>Name:</b> <code>{safe_name}</code>\n"
                f"⚙️ <b>Size:</b> <b>{get_size(latest_size)}</b>"
                f"{extra_line}"
            )
            markup = InlineKeyboardMarkup([
                [InlineKeyboardButton("📥 Get File", url=f"https://t.me/{temp.U_NAME}?start=file_{latest_id}")]
            ])

            u_limit = int(get_bot_setting('NOTIFY_USERS_LIMIT', 5) or 5)
            g_limit = int(get_bot_setting('NOTIFY_GROUPS_LIMIT', 3) or 3)
            user_ids, group_ids = await db.get_random_active_targets(user_limit=u_limit, group_limit=g_limit)

            await _send_copy_to_admin_log(client, msg_text, reply_markup=markup)

            for chat_id in user_ids + group_ids:
                try:
                    await client.send_message(
                        chat_id=chat_id,
                        text=msg_text,
                        parse_mode=enums.ParseMode.HTML,
                        reply_markup=markup,
                        disable_web_page_preview=True,
                    )
                except FloodWait as e:
                    await asyncio.sleep(e.value)
                except (UserIsBlocked, PeerIdInvalid):
                    continue
                except Exception:
                    continue
                await asyncio.sleep(0.5)
        except asyncio.CancelledError:
            raise
        except Exception as e:
            logger.error(f"Error in _notify_worker: {e}")
            await asyncio.sleep(5)


async def _promo_worker(client: Client):
    last_promo_at = await db.get_last_promo_at()
    while True:
        try:
            await asyncio.sleep(1800)
            if not get_bot_setting('AUTO_PROMO', False) or get_bot_setting('MAINTENANCE_MODE', False):
                continue
            interval_sec = max(1, int(get_bot_setting('PROMO_INTERVAL_HOURS', 4) or 4)) * 3600
            now_ts = time.time()
            if (now_ts - last_promo_at) >= interval_sec:
                await send_promo_cycle(client)
                last_promo_at = now_ts
        except asyncio.CancelledError:
            raise
        except Exception as e:
            logger.error(f"Error in _promo_worker: {e}")


def start_automation_tasks(client: Client):
    global _PROMO_TASK, _NOTIFY_TASK
    if _PROMO_TASK is None or _PROMO_TASK.done():
        _PROMO_TASK = asyncio.create_task(_promo_worker(client))
    if _NOTIFY_TASK is None or _NOTIFY_TASK.done():
        _NOTIFY_TASK = asyncio.create_task(_notify_worker(client))


def stop_automation_tasks():
    for task in (_PROMO_TASK, _NOTIFY_TASK):
        if task and not task.done():
            task.cancel()


# --- ADMIN BOT SETTINGS PANEL ---

@Client.on_message(filters.command('settings') & filters.user(ADMINS))
async def bot_settings_command(client, message):
    await refresh_bot_settings()
    if message.chat.type != enums.ChatType.PRIVATE:
        return await message.reply_text("⚙️ Please use <code>/settings</code> in PM so only admins see controls.", parse_mode=enums.ParseMode.HTML)
    await message.reply_text(
        build_admin_settings_text(),
        parse_mode=enums.ParseMode.HTML,
        reply_markup=build_admin_settings_markup(),
    )


@Client.on_callback_query(filters.regex(r"^bset#") & filters.user(ADMINS))
async def bot_settings_callback(client, query):
    parts = query.data.split("#", 2)
    if len(parts) != 3:
        return await query.answer()
    _, action, key = parts

    if action == "toggle":
        upper_key = key.upper()
        new_val = not bool(get_bot_setting(upper_key, False))
        await set_bot_setting(upper_key, new_val)
        await query.answer(f"{upper_key} = {'ON' if new_val else 'OFF'}")
    elif action == "cycle" and key == "DELETE_DELAY_MIN":
        choices = [5, 10, 15, 30]
        cur = get_bot_setting('DELETE_DELAY_MIN', 10)
        nxt = choices[(choices.index(cur) + 1) % len(choices)] if cur in choices else 10
        await set_bot_setting('DELETE_DELAY_MIN', nxt)
        await query.answer(f"DELETE_DELAY_MIN = {nxt}m")
    elif action == "cycle" and key == "PROMO_INTERVAL_HOURS":
        choices = [2, 4, 6, 12, 24]
        cur = get_bot_setting('PROMO_INTERVAL_HOURS', 4)
        nxt = choices[(choices.index(cur) + 1) % len(choices)] if cur in choices else 4
        await set_bot_setting('PROMO_INTERVAL_HOURS', nxt)
        await query.answer(f"PROMO_INTERVAL_HOURS = {nxt}h")
    elif action == "cycle" and key == "NOTIFY_LIMITS":
        presets = [(3, 2), (5, 3), (10, 5), (15, 8)]
        cur = (int(get_bot_setting('NOTIFY_USERS_LIMIT', 5) or 5), int(get_bot_setting('NOTIFY_GROUPS_LIMIT', 3) or 3))
        nxt_u, nxt_g = presets[(presets.index(cur) + 1) % len(presets)] if cur in presets else (5, 3)
        await set_bot_setting('NOTIFY_USERS_LIMIT', nxt_u)
        await set_bot_setting('NOTIFY_GROUPS_LIMIT', nxt_g)
        await query.answer(f"Notify limits: {nxt_u} users, {nxt_g} groups")
    elif action == "reset":
        temp.BOT_SETTINGS = await db.reset_bot_settings()
        await query.answer("Settings reset to defaults!")
    elif action == "promo_now":
        sent = await send_promo_cycle(client)
        return await query.answer(f"Promo sent to {sent} random group(s)!", show_alert=True)

    try:
        await query.message.edit_text(
            build_admin_settings_text(),
            parse_mode=enums.ParseMode.HTML,
            reply_markup=build_admin_settings_markup(),
        )
    except MessageNotModified:
        pass


# --- CUSTOM PROMO COMMANDS ---

@Client.on_message(filters.command('addpromo') & filters.private & filters.user(ADMINS))
async def add_promo_command(client, message):
    if len(message.text.split(None, 1)) < 2:
        return await message.reply("Usage: <code>/addpromo Your promo text here</code>", parse_mode=enums.ParseMode.HTML)
    text = message.text.split(None, 1)[1].strip()
    total = await db.add_promo_text(text)
    await message.reply(f"✅ Promo text added! Total custom promos: <code>{total}</code>", parse_mode=enums.ParseMode.HTML)


@Client.on_message(filters.command('listpromo') & filters.private & filters.user(ADMINS))
async def list_promo_command(client, message):
    texts = await db.get_promo_texts()
    if not texts:
        return await message.reply("No custom promo texts saved. Use <code>/addpromo &lt;text&gt;</code> to add one.", parse_mode=enums.ParseMode.HTML)
    out = "<b>📢 Custom Promo Texts:</b>\n\n"
    for idx, t in enumerate(texts, 1):
        out += f"{idx}. {html.escape(t[:120])}\n"
    out += "\n<i>Use /delpromo &lt;number&gt; to remove one.</i>"
    await message.reply(out, parse_mode=enums.ParseMode.HTML)


@Client.on_message(filters.command('delpromo') & filters.private & filters.user(ADMINS))
async def del_promo_command(client, message):
    if len(message.command) < 2 or not message.command[1].isdigit():
        return await message.reply("Usage: <code>/delpromo &lt;number&gt;</code>", parse_mode=enums.ParseMode.HTML)
    idx = int(message.command[1]) - 1
    if await db.delete_promo_text(idx):
        await message.reply("✅ Custom promo text deleted.")
    else:
        await message.reply("❌ Invalid promo number.")


# --- ADMIN PM PURGE (/cleanpm) ---

async def _run_pm_purge(client: Client, chat_id: int, start_id: int, end_id: int, status_msg):
    PM_PURGE_STOP.discard(chat_id)
    deleted_total = 0
    note = None
    current_end = end_id
    stop_markup = InlineKeyboardMarkup([[InlineKeyboardButton("🛑 Stop", callback_data=f"pmpurge#stop#{chat_id}")]])

    while current_end >= start_id:
        if chat_id in PM_PURGE_STOP:
            PM_PURGE_STOP.discard(chat_id)
            try:
                await status_msg.edit_text(
                    f"🛑 PM cleanup stopped. Deleted <code>{deleted_total:,}</code> messages.",
                    parse_mode=enums.ParseMode.HTML,
                )
                asyncio.create_task(safe_delete(status_msg, 6))
            except Exception:
                pass
            return

        batch_start = max(start_id, current_end - 99)
        ids = [mid for mid in range(batch_start, current_end + 1) if mid != status_msg.id]
        if ids:
            try:
                res = await client.delete_messages(chat_id, ids)
                deleted_total += res if isinstance(res, int) else len(ids)
            except FloodWait as e:
                await asyncio.sleep(e.value)
                continue
            except Exception as e:
                # Fall back to 10-ID sub-batches so <48h messages near the 48h cutoff still get removed
                hit_wall = False
                for sub_end in range(current_end, batch_start - 1, -10):
                    sub_ids = [mid for mid in range(max(batch_start, sub_end - 9), sub_end + 1) if mid != status_msg.id]
                    if not sub_ids:
                        continue
                    try:
                        sub_res = await client.delete_messages(chat_id, sub_ids)
                        deleted_total += sub_res if isinstance(sub_res, int) else len(sub_ids)
                    except FloodWait as fe:
                        await asyncio.sleep(fe.value)
                    except Exception:
                        hit_wall = True
                        break
                    await asyncio.sleep(0.05)
                if hit_wall or True:
                    note = "Telegram restricts bots from deleting PM messages older than 48 hours."
                    logger.debug(f"/cleanpm stopped at {batch_start}: {e}")
                    break

        current_end = batch_start - 1
        if (end_id - current_end) % 500 == 0 and current_end >= start_id:
            try:
                await status_msg.edit_text(
                    f"🧹 Cleaning PM...\n• Deleted: <code>{deleted_total:,}</code>\n• Remaining IDs: <code>{current_end:,}</code>",
                    parse_mode=enums.ParseMode.HTML,
                    reply_markup=stop_markup,
                )
            except Exception:
                pass
        await asyncio.sleep(0.2)

    summary = f"✅ <b>PM cleaned!</b>\n• Deleted: <code>{deleted_total:,}</code>"
    if note:
        summary += f"\nℹ️ <i>{note}</i>"
    try:
        await status_msg.edit_text(summary, parse_mode=enums.ParseMode.HTML)
        asyncio.create_task(safe_delete(status_msg, 8))
    except Exception:
        pass


@Client.on_message(filters.command(['cleanpm', 'purgepm']) & filters.private & filters.user(ADMINS))
async def clean_pm_command(client, message):
    if message.reply_to_message:
        status_msg = await message.reply_text("🧹 Cleaning PM messages...")
        await _run_pm_purge(client, message.chat.id, message.reply_to_message.id, message.id, status_msg)
        return

    last_500 = max(1, message.id - 500)
    btn = InlineKeyboardMarkup([
        [InlineKeyboardButton("🗑 Clean 1 → Latest", callback_data=f"pmpurge#run#1#{message.id}")],
        [InlineKeyboardButton("🧹 Clean Last 500 Msgs", callback_data=f"pmpurge#run#{last_500}#{message.id}")],
        [InlineKeyboardButton("❌ Cancel", callback_data="pmpurge#cancel#0")],
    ])
    await message.reply_text(
        "<b>🧹 Clean Bot PM Messages</b>\n\n"
        "Choose range to purge (note: Telegram only allows bots to delete PM messages up to 48 hours old):",
        parse_mode=enums.ParseMode.HTML,
        reply_markup=btn,
    )


@Client.on_callback_query(filters.regex(r"^pmpurge#") & filters.user(ADMINS))
async def clean_pm_callback(client, query):
    parts = query.data.split("#")
    action = parts[1] if len(parts) > 1 else ""

    if action == "cancel":
        await safe_delete(query.message)
        return await query.answer("Cancelled.")

    if action == "stop" and len(parts) >= 3:
        PM_PURGE_STOP.add(int(parts[2]))
        return await query.answer("Stopping PM cleanup...")

    if action == "run" and len(parts) == 4:
        start_id, end_id = int(parts[2]), int(parts[3])
        await query.answer("Cleaning PM...")
        await query.message.edit_text(
            f"🧹 Cleaning PM messages <code>{start_id:,}</code> → <code>{end_id:,}</code>...",
            parse_mode=enums.ParseMode.HTML,
            reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton("🛑 Stop", callback_data=f"pmpurge#stop#{query.message.chat.id}")]]),
        )
        await _run_pm_purge(client, query.message.chat.id, start_id, end_id, query.message)
