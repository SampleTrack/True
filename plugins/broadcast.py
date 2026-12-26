import asyncio
import time

from pyrogram import Client, filters
from pyrogram.errors import FloodWait, MessageNotModified
from pyrogram.types import InlineKeyboardButton, InlineKeyboardMarkup

from database.users_chats_db import db
from info import ADMINS
from utils import temp

lock = asyncio.Lock()
MAX_FLOOD_RETRIES = 3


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
        await message.edit(text, reply_markup=reply_markup)
    except MessageNotModified:
        pass
    except FloodWait as e:
        await asyncio.sleep(e.value)
        try:
            await message.edit(text, reply_markup=reply_markup)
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
    b_sts = await message.reply_text(text='Broadcasting your message to users...')
    start_time = time.time()
    done, failed, success = 0, 0, 0
    time_taken = "0s"

    async with lock:
        temp.USERS_CANCEL = False
        users = await db.get_all_users()
        total_users = await db.total_users_count()
        try:
            async for user in users:
                time_taken = get_readable_time(time.time() - start_time)
                if temp.USERS_CANCEL:
                    await _safe_edit(
                        b_sts,
                        f"Users broadcast cancelled!\nCompleted in {time_taken}\n\n"
                        f"Total Users: <code>{total_users}</code>\n"
                        f"Completed: <code>{done} / {total_users}</code>\n"
                        f"Success: <code>{success}</code>\nFailed: <code>{failed}</code>",
                    )
                    return

                sts = await broadcast_messages(int(user['id']), b_msg, pin)
                if sts == 'Success':
                    success += 1
                else:
                    failed += 1
                done += 1

                if done % 20 == 0:
                    btn = [[InlineKeyboardButton('CANCEL', callback_data='broadcast_cancel#users')]]
                    await _safe_edit(
                        b_sts,
                        f"Users broadcast in progress...\n\n"
                        f"Total Users: <code>{total_users}</code>\n"
                        f"Completed: <code>{done} / {total_users}</code>\n"
                        f"Success: <code>{success}</code>\nFailed: <code>{failed}</code>",
                        reply_markup=InlineKeyboardMarkup(btn),
                    )

            await _safe_edit(
                b_sts,
                f"Users broadcast completed.\nCompleted in {time_taken}\n\n"
                f"Total Users: <code>{total_users}</code>\n"
                f"Completed: <code>{done} / {total_users}</code>\n"
                f"Success: <code>{success}</code>\nFailed: <code>{failed}</code>",
            )
        finally:
            temp.USERS_CANCEL = False


@Client.on_message(filters.command(["grp_broadcast", "pin_grp_broadcast"]) & filters.user(ADMINS) & filters.reply)
async def groups_broadcast(bot, message):
    if lock.locked():
        return await message.reply('Currently broadcasting is in progress. Please wait until it is completed.')

    pin = message.command[0] == 'pin_grp_broadcast'
    b_msg = message.reply_to_message
    b_sts = await message.reply_text(text='Broadcasting your message to groups...')
    start_time = time.time()
    done, failed, success = 0, 0, 0
    time_taken = "0s"

    async with lock:
        temp.GROUPS_CANCEL = False
        chats = await db.get_all_chats()
        total_chats = await db.total_chat_count()
        try:
            async for chat in chats:
                time_taken = get_readable_time(time.time() - start_time)
                if temp.GROUPS_CANCEL:
                    await _safe_edit(
                        b_sts,
                        f"Groups broadcast cancelled!\nCompleted in {time_taken}\n\n"
                        f"Total Groups: <code>{total_chats}</code>\n"
                        f"Completed: <code>{done} / {total_chats}</code>\n"
                        f"Success: <code>{success}</code>\nFailed: <code>{failed}</code>",
                    )
                    return

                sts = await groups_broadcast_messages(int(chat['id']), b_msg, pin)
                if sts == 'Success':
                    success += 1
                else:
                    failed += 1
                done += 1

                if done % 20 == 0:
                    btn = [[InlineKeyboardButton('CANCEL', callback_data='broadcast_cancel#groups')]]
                    await _safe_edit(
                        b_sts,
                        f"Groups broadcast in progress...\n\n"
                        f"Total Groups: <code>{total_chats}</code>\n"
                        f"Completed: <code>{done} / {total_chats}</code>\n"
                        f"Success: <code>{success}</code>\nFailed: <code>{failed}</code>",
                        reply_markup=InlineKeyboardMarkup(btn),
                    )

            await _safe_edit(
                b_sts,
                f"Groups broadcast completed.\nCompleted in {time_taken}\n\n"
                f"Total Groups: <code>{total_chats}</code>\n"
                f"Completed: <code>{done} / {total_chats}</code>\n"
                f"Success: <code>{success}</code>\nFailed: <code>{failed}</code>",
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
