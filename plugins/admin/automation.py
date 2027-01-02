import asyncio
import html
import logging
import random
import time
from typing import Optional

from pyrogram import Client, enums, filters
from pyrogram.errors import FloodWait, PeerIdInvalid, UserIsBlocked
from pyrogram.types import InlineKeyboardButton, InlineKeyboardMarkup

from database.users_chats_db import db, ist_now
from info import ADMINS, LOG_CHANNEL, PROTECT_CONTENT
from utils import (
    build_admin_settings_markup,
    build_admin_settings_text,
    get_bot_setting,
    get_setting_tab,
    get_size,
    refresh_bot_settings,
    safe_edit_or_replace,
    set_bot_setting,
    temp,
)

logger = logging.getLogger(__name__)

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
    await _send_copy_to_admin_log(client, f"<b>📢 Auto-Promo Sent ({sent} groups)</b>\n\n<blockquote>{text}</blockquote>", reply_markup=markup)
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
            extra_line = f"\n➕ <i>+{extra} more file(s) added</i>" if extra > 0 else ""

            msg_text = (
                "<b>🆕 New File Added</b>\n\n"
                f"<blockquote>📂 <b>Name:</b> <code>{safe_name}</code>\n"
                f"💾 <b>Size:</b> <code>{get_size(latest_size)}</code>"
                f"{extra_line}</blockquote>"
            )
            pre = "filep" if get_bot_setting('PROTECT_CONTENT', PROTECT_CONTENT) else "file"
            markup = InlineKeyboardMarkup([
                [InlineKeyboardButton("📂 Get File in Channel", url=f"https://t.me/{temp.U_NAME}?start={pre}_{latest_id}")]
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
                    if isinstance(chat_id, int) and chat_id > 0:
                        await db.mark_users_blocked([chat_id], blocked=True)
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
        build_admin_settings_text("search"),
        parse_mode=enums.ParseMode.HTML,
        reply_markup=build_admin_settings_markup("search"),
    )


@Client.on_callback_query(filters.regex(r"^bset#") & filters.user(ADMINS))
async def bot_settings_callback(client, query):
    parts = query.data.split("#", 2)
    if len(parts) != 3:
        return await query.answer()
    _, action, key = parts

    active_tab = "search"
    if action == "tab":
        active_tab = key
        await query.answer()
    elif action == "toggle":
        upper_key = key.upper()
        new_val = not bool(get_bot_setting(upper_key, False))
        await set_bot_setting(upper_key, new_val)
        active_tab = get_setting_tab(upper_key)
        await query.answer(f"{upper_key} = {'ON' if new_val else 'OFF'}")
    elif action == "cycle" and key == "DELETE_DELAY_MIN":
        choices = [5, 10, 15, 30]
        cur = get_bot_setting('DELETE_DELAY_MIN', 10)
        nxt = choices[(choices.index(cur) + 1) % len(choices)] if cur in choices else 10
        await set_bot_setting('DELETE_DELAY_MIN', nxt)
        active_tab = "delivery"
        await query.answer(f"DELETE_DELAY_MIN = {nxt}m")
    elif action == "cycle" and key == "PROMO_INTERVAL_HOURS":
        choices = [2, 4, 6, 12, 24]
        cur = get_bot_setting('PROMO_INTERVAL_HOURS', 4)
        nxt = choices[(choices.index(cur) + 1) % len(choices)] if cur in choices else 4
        await set_bot_setting('PROMO_INTERVAL_HOURS', nxt)
        active_tab = "access"
        await query.answer(f"PROMO_INTERVAL_HOURS = {nxt}h")
    elif action == "cycle" and key == "NOTIFY_LIMITS":
        presets = [(3, 2), (5, 3), (10, 5), (15, 8)]
        cur = (int(get_bot_setting('NOTIFY_USERS_LIMIT', 5) or 5), int(get_bot_setting('NOTIFY_GROUPS_LIMIT', 3) or 3))
        nxt_u, nxt_g = presets[(presets.index(cur) + 1) % len(presets)] if cur in presets else (5, 3)
        await set_bot_setting('NOTIFY_USERS_LIMIT', nxt_u)
        await set_bot_setting('NOTIFY_GROUPS_LIMIT', nxt_g)
        active_tab = "access"
        await query.answer(f"Notify batch: {nxt_u} users, {nxt_g} groups")
    elif action == "reset":
        temp.BOT_SETTINGS = await db.reset_bot_settings()
        active_tab = "system"
        await query.answer("Settings reset to defaults!")
    elif action == "promo_now":
        sent = await send_promo_cycle(client)
        return await query.answer(f"Promo sent to {sent} random group(s)!", show_alert=True)

    await safe_edit_or_replace(
        query.message,
        build_admin_settings_text(active_tab),
        reply_markup=build_admin_settings_markup(active_tab),
        parse_mode=enums.ParseMode.HTML,
    )


# --- CUSTOM PROMO COMMANDS ---

@Client.on_message(filters.command('addpromo') & filters.private & filters.user(ADMINS))
async def add_promo_command(client, message):
    if len(message.text.split(None, 1)) < 2:
        return await message.reply("Usage: <code>/addpromo Your promo text here</code>", parse_mode=enums.ParseMode.HTML)
    text = message.text.split(None, 1)[1].strip()
    total = await db.add_promo_text(text)
    await message.reply(f"✓ <b>Promo added!</b> Total custom promos: <code>{total}</code>", parse_mode=enums.ParseMode.HTML)


@Client.on_message(filters.command('listpromo') & filters.private & filters.user(ADMINS))
async def list_promo_command(client, message):
    texts = await db.get_promo_texts()
    if not texts:
        return await message.reply("No custom promo texts saved. Use <code>/addpromo &lt;text&gt;</code> to add one.", parse_mode=enums.ParseMode.HTML)
    items = [f"{idx}. {html.escape(t[:120])}" for idx, t in enumerate(texts, 1)]
    out = (
        "<b>📢 Custom Promo Texts</b>\n\n"
        f"<blockquote>{chr(10).join(items)}</blockquote>\n\n"
        "<i>Use <code>/delpromo &lt;number&gt;</code> to remove one.</i>"
    )
    await message.reply(out, parse_mode=enums.ParseMode.HTML)


@Client.on_message(filters.command('delpromo') & filters.private & filters.user(ADMINS))
async def del_promo_command(client, message):
    if len(message.command) < 2 or not message.command[1].isdigit():
        return await message.reply("Usage: <code>/delpromo &lt;number&gt;</code>", parse_mode=enums.ParseMode.HTML)
    idx = int(message.command[1]) - 1
    if await db.delete_promo_text(idx):
        await message.reply("✓ Custom promo text deleted.")
    else:
        await message.reply("✕ Invalid promo number.")
