import asyncio
import base64
import json
import logging
import os
import random
import re
import time

from pyrogram import Client, enums, filters
from pyrogram.errors import BadRequest, ChatAdminRequired, FloodWait, PeerIdInvalid, UserIsBlocked
from pyrogram.types import InlineKeyboardButton, InlineKeyboardMarkup

from Script import script
from database.ia_filterdb import (
    Media,
    delete_file_by_id,
    get_file_details,
    invalidate_media_cache,
    unpack_new_file_id,
)
from database.users_chats_db import db
from info import (
    ADMINS,
    AUTH_CHANNEL,
    BOT_VERSION,
    CHANNELS,
    HOW_TO_VERIFY,
    IS_VERIFY,
    LOG_CHANNEL,
    PICS,
    PROTECT_CONTENT,
    UPDATE_CHANNEL,
)
from utils import (
    TTLCache,
    add_new_user,
    build_home_screen,
    check_token,
    check_verification,
    format_media_caption,
    get_bot_setting,
    get_force_sub_link,
    get_size,
    get_token,
    get_verify_status,
    is_maintenance_active,
    is_subscribed,
    temp,
    verify_user,
)

logger = logging.getLogger(__name__)

BATCH_FILES = TTLCache(maxsize=100, ttl=3600)


@Client.on_message(filters.command(["help", "about"]) & filters.incoming)
async def help_about_cmd(client, message):
    if not message.from_user or is_maintenance_active(message.from_user.id):
        return
    cmd = message.command[0].lower()
    text = (
        script.HELP_TXT.format(message.from_user.mention, temp.U_NAME)
        if cmd == "help"
        else script.ABOUT_TXT.format(temp.B_NAME, BOT_VERSION)
    )
    btn = InlineKeyboardMarkup([[InlineKeyboardButton('🏠 Home', callback_data='start'), InlineKeyboardButton('🔐 Close', callback_data='close_data')]])
    await message.reply_text(text, parse_mode=enums.ParseMode.HTML, reply_markup=btn, disable_web_page_preview=True)


@Client.on_message(filters.command("ping") & filters.incoming)
async def ping_cmd(client, message):
    t0 = time.monotonic()
    msg = await message.reply_text("⚡ Checking ping...")
    ms = int((time.monotonic() - t0) * 1000)
    uptime_s = int(max(0.0, time.monotonic() - temp.STARTED_AT))
    h, rem = divmod(uptime_s, 3600)
    m, s = divmod(rem, 60)
    await msg.edit_text(
        f"🏓 <b>Pong!</b> <code>{ms} ms</code>\n"
        f"⏱ <b>Uptime:</b> <code>{h}h {m}m {s}s</code>\n"
        f"⚡ <b>Version:</b> <code>v{BOT_VERSION}</code>",
        parse_mode=enums.ParseMode.HTML,
    )


async def _send_home_reply(message, caption, reply_markup):
    try:
        if PICS:
            await message.reply_photo(
                photo=random.choice(PICS),
                caption=caption,
                reply_markup=reply_markup,
                parse_mode=enums.ParseMode.HTML,
            )
            return
    except Exception:
        pass
    await message.reply_text(
        caption,
        reply_markup=reply_markup,
        parse_mode=enums.ParseMode.HTML,
        disable_web_page_preview=True,
    )


@Client.on_message(filters.command("start") & filters.incoming)
async def start(client, message):
    if not message.from_user:
        return

    if is_maintenance_active(message.from_user.id):
        if message.chat.type == enums.ChatType.PRIVATE:
            await message.reply_text("🛠️ <b>Bot is currently under maintenance.</b>\nPlease try again later.", parse_mode=enums.ParseMode.HTML)
        return

    if not await db.is_user_exist(message.from_user.id):
        await add_new_user(client, message.from_user)

    if len(message.command) != 2:
        caption, reply_markup = build_home_screen(message.from_user)
        await _send_home_reply(message, caption, reply_markup)
        return

    data = message.command[1]

    if data in ["subscribe", "error", "okay", "help"]:
        caption, reply_markup = build_home_screen(message.from_user)
        await _send_home_reply(message, caption, reply_markup)
        return

    if AUTH_CHANNEL and not await is_subscribed(client, message):
        try:
            invite_link = await get_force_sub_link(client)
        except ChatAdminRequired:
            logger.error("❌ CRITICAL: Bot must be Admin in the ForceSub channel!")
            return
        except Exception as e:
            logger.error(f"Error creating invite link: {e}")
            return

        pre = 'checksubp' if data.startswith('filep_') else 'checksub'
        sub_file_id = data.split("_", 1)[1] if "_" in data else data
        btn = [
            [InlineKeyboardButton("📢 Jᴏɪɴ Uᴘᴅᴀᴛᴇs Cʜᴀɴɴᴇʟ", url=invite_link)],
            [InlineKeyboardButton("✅ Cʟᴀɪᴍ Aᴄᴄᴇss", callback_data=f"{pre}#{sub_file_id}")],
        ]
        try:
            await client.send_message(
                chat_id=message.from_user.id,
                text=script.FORCE_SUB_TEXT,
                reply_markup=InlineKeyboardMarkup(btn),
                parse_mode=enums.ParseMode.MARKDOWN,
            )
        except (UserIsBlocked, PeerIdInvalid):
            await message.reply("Please start me in private chat first to access this file.")
        except Exception as e:
            logger.error(f"Force Sub Display Error: {e}")
            try:
                await client.send_message(
                    chat_id=message.from_user.id,
                    text="⚠️ **Join our channel to continue using this bot.**",
                    reply_markup=InlineKeyboardMarkup(btn),
                    parse_mode=enums.ParseMode.MARKDOWN,
                )
            except Exception:
                pass
        return

    if "_" in data:
        pre, file_id = data.split('_', 1)
    else:
        pre, file_id = "", data

    prefix = data.split("-", 1)[0]
    live_protect = (pre in ('filep', 'checksubp')) or bool(get_bot_setting('PROTECT_CONTENT', PROTECT_CONTENT))

    if prefix == "verify":
        parts = data.split("-", 3)
        if len(parts) < 4:
            return await message.reply_text(
                text="<b>Invalid or Expired Link!</b>",
                protect_content=live_protect,
                parse_mode=enums.ParseMode.HTML,
            )
        _, userid, token, fileid = parts
        if str(message.from_user.id) != str(userid):
            return await message.reply_text(
                text="<b>Invalid or Expired Link!</b>",
                protect_content=live_protect,
                parse_mode=enums.ParseMode.HTML,
            )
        is_valid = await check_token(client, message.from_user, token)
        if is_valid:
            buttons = []
            if fileid:
                buttons.append([InlineKeyboardButton("📂 Get Your File", url=f"https://t.me/{temp.U_NAME}?start=file_{fileid}")])
            buttons.append([InlineKeyboardButton("📢 Updates Channel", url=UPDATE_CHANNEL)])
            await message.reply_text(
                text=script.VERIFY_SUC.format(a=message.from_user.mention),
                protect_content=live_protect,
                reply_markup=InlineKeyboardMarkup(buttons),
                parse_mode=enums.ParseMode.HTML,
            )
            await verify_user(client, message.from_user, token)
            return
        return await message.reply_text(
            text="<b>Invalid or Expired Link!</b>",
            protect_content=live_protect,
            parse_mode=enums.ParseMode.HTML,
        )

    if get_bot_setting('IS_VERIFY', IS_VERIFY) and not await check_verification(client, message.from_user):
        token_url = await get_token(client, message.from_user, f"https://telegram.me/{temp.U_NAME}?start=", file_id)
        if not token_url:
            return await message.reply_text(
                "<b>Verification service is temporarily unavailable. Please try again shortly.</b>",
                parse_mode=enums.ParseMode.HTML,
            )
        btn = [[
            InlineKeyboardButton("Verify", url=token_url),
            InlineKeyboardButton("How To Verify", url=HOW_TO_VERIFY),
        ]]
        try:
            await client.send_message(
                chat_id=message.from_user.id,
                text=script.VERIFY_MSG.format(a=message.from_user.mention),
                protect_content=live_protect,
                disable_web_page_preview=True,
                parse_mode=enums.ParseMode.HTML,
                reply_markup=InlineKeyboardMarkup(btn),
            )
        except (UserIsBlocked, PeerIdInvalid):
            await message.reply("Please start me in private chat first to verify your account.")
        return

    if prefix == "BATCH":
        sts = await message.reply("Please wait...")
        batch_id = data.split("-", 1)[1]
        msgs = BATCH_FILES.get(batch_id)
        if not msgs:
            file = await client.download_media(batch_id)
            if not file:
                await sts.edit("FAILED")
                return await client.send_message(LOG_CHANNEL, "UNABLE TO DOWNLOAD BATCH FILE.") if LOG_CHANNEL else None
            try:
                with open(file, 'r', encoding='utf-8') as file_data:
                    msgs = json.loads(file_data.read())
            except Exception:
                await sts.edit("FAILED")
                return await client.send_message(LOG_CHANNEL, "UNABLE TO OPEN FILE.") if LOG_CHANNEL else None
            finally:
                if os.path.exists(file):
                    os.remove(file)
            BATCH_FILES[batch_id] = msgs

        for msg in msgs:
            title = msg.get("title")
            size = get_size(int(msg.get("size", 0)))
            f_caption = format_media_caption(title, size, msg.get("caption", ""), is_batch=True)
            msg_protect = bool(msg.get('protect', False)) or live_protect
            try:
                await client.send_cached_media(
                    chat_id=message.from_user.id,
                    file_id=msg.get("file_id"),
                    caption=f_caption,
                    protect_content=msg_protect,
                    parse_mode=enums.ParseMode.HTML,
                )
            except FloodWait as e:
                await asyncio.sleep(e.value)
                await client.send_cached_media(
                    chat_id=message.from_user.id,
                    file_id=msg.get("file_id"),
                    caption=f_caption,
                    protect_content=msg_protect,
                    parse_mode=enums.ParseMode.HTML,
                )
            except Exception as e:
                logger.warning(e, exc_info=True)
                continue
            await asyncio.sleep(1)
        await sts.delete()
        return

    elif prefix == "DSTORE":
        sts = await message.reply("Please wait...")
        b_string = data.split("-", 1)[1]
        try:
            decoded = (base64.urlsafe_b64decode(b_string + "=" * (-len(b_string) % 4))).decode("ascii")
            parts = decoded.split("_", 3)
            if len(parts) == 4:
                f_msg_id, l_msg_id, f_chat_id, protect = parts
            elif len(parts) == 3:
                f_msg_id, l_msg_id, f_chat_id = parts
                protect = "/pbatch" if live_protect else "batch"
            else:
                raise ValueError("Invalid DSTORE payload")
            f_msg_id_int, l_msg_id_int, f_chat_id_int = int(f_msg_id), int(l_msg_id), int(f_chat_id)
        except Exception as e:
            logger.warning(f"Invalid DSTORE link: {e}")
            return await sts.edit("Invalid or corrupted link.")

        is_protected = (protect == "/pbatch") or live_protect
        async for msg in client.iter_messages(f_chat_id_int, l_msg_id_int, f_msg_id_int):
            if msg.media:
                media = getattr(msg, msg.media.value, None)
                file_name = getattr(media, 'file_name', '') if media else ''
                file_size = get_size(getattr(media, 'file_size', 0)) if media else ''
                f_caption = format_media_caption(file_name, file_size, getattr(msg, 'caption', ''), is_batch=True)
                try:
                    await msg.copy(message.from_user.id, caption=f_caption, protect_content=is_protected, parse_mode=enums.ParseMode.HTML)
                except FloodWait as e:
                    await asyncio.sleep(e.value)
                    await msg.copy(message.from_user.id, caption=f_caption, protect_content=is_protected, parse_mode=enums.ParseMode.HTML)
                except Exception as e:
                    logger.exception(e)
                    continue
            elif msg.empty:
                continue
            else:
                try:
                    await msg.copy(message.from_user.id, protect_content=is_protected)
                except FloodWait as e:
                    await asyncio.sleep(e.value)
                    await msg.copy(message.from_user.id, protect_content=is_protected)
                except Exception as e:
                    logger.exception(e)
                    continue
            await asyncio.sleep(1)
        return await sts.delete()

    files_ = await get_file_details(file_id)
    if not files_:
        try:
            decoded_data = (base64.urlsafe_b64decode(data + "=" * (-len(data) % 4))).decode("ascii")
            pre, decoded_file_id = decoded_data.split("_", 1)
            msg = await client.send_cached_media(
                chat_id=message.from_user.id,
                file_id=decoded_file_id,
                protect_content=(pre == 'filep') or live_protect,
            )
            media = getattr(msg, msg.media.value, None) if msg.media else None
            if media:
                title = getattr(media, 'file_name', 'File')
                size = get_size(getattr(media, 'file_size', 0))
                f_caption = format_media_caption(title, size, f"<code>{title}</code>")
                await msg.edit_caption(f_caption, parse_mode=enums.ParseMode.HTML)
            return
        except (UserIsBlocked, PeerIdInvalid):
            return await message.reply("Please start me in private chat first to receive files.")
        except Exception:
            return await message.reply('No such file exists.')

    files = files_[0]
    title = files.file_name
    size = get_size(files.file_size)
    f_caption = format_media_caption(title, size, files.caption)
    try:
        await client.send_cached_media(
            chat_id=message.from_user.id,
            file_id=file_id,
            caption=f_caption,
            protect_content=live_protect,
            parse_mode=enums.ParseMode.HTML,
        )
    except BadRequest as e:
        err_up = str(e).upper()
        if "FILE_ID_INVALID" in err_up or "MEDIA_EMPTY" in err_up:
            await delete_file_by_id(file_id)
            return await message.reply("This file is no longer available and was removed from the index.")
        logger.warning(f"Failed sending file {file_id}: {e}")
    except (UserIsBlocked, PeerIdInvalid):
        await message.reply("Please start me in private chat first to receive files.")


@Client.on_message(filters.command("verification") & filters.private)
async def verification(client, message):
    user = message.from_user
    if not user:
        return
    verify_status = await get_verify_status(user.id)
    expire_date = verify_status.get("date", "N/A")
    expire_time = verify_status.get("time", "N/A")

    if not get_bot_setting('IS_VERIFY', IS_VERIFY):
        text = "<b>🔐 Verification:</b> Currently <code>OFF</code> (free access)."
    elif await check_verification(client, user):
        text = f"Status: Verified ☑\n\nExpire Date: {expire_date}\nExpire Time: {expire_time}\n"
    else:
        text = f"Status: Not Verified ❌\nExpired on: {expire_date} {expire_time}"

    await message.reply_text(text, parse_mode=enums.ParseMode.HTML)


@Client.on_message(filters.command('channel') & filters.user(ADMINS))
async def channel_info(bot, message):
    try:
        if isinstance(CHANNELS, (int, str)):
            channels = [CHANNELS]
        elif isinstance(CHANNELS, list):
            channels = CHANNELS
        else:
            raise ValueError("Unexpected type of CHANNELS")

        if not channels:
            await message.reply("No channels or groups found in CHANNELS variable.")
            return

        text = '📑 **Indexed channels/groups**\n'
        for channel in channels:
            chat = await bot.get_chat(channel)
            text += f'\n👥 **Title:** {chat.title or chat.first_name}'
            text += f'\n🆔 **ID:** {chat.id}'

            if chat.username:
                text += f'\n🌐 **Username:** @{chat.username}\n'
            else:
                invite_link = await bot.export_chat_invite_link(chat.id)
                text += f'\n🔗 **Invite:** {invite_link}\n'

        text += f'**Total:** {len(channels)}'

        if len(text) < 4096:
            await message.reply(text, disable_web_page_preview=True)
        else:
            file = 'Indexed_channels.txt'
            try:
                with open(file, 'w', encoding='utf-8') as f:
                    f.write(text)
                await message.reply_document(file)
            finally:
                if os.path.exists(file):
                    os.remove(file)
    except Exception as e:
        await message.reply(f"An error occurred: {str(e)}")


@Client.on_message(filters.command('logs') & filters.user(ADMINS))
async def log_file(bot, message):
    """Send log file"""
    try:
        await message.reply_document('TelegramBot.log')
    except Exception as e:
        await message.reply(str(e))


@Client.on_message(filters.command('delete') & filters.user(ADMINS))
async def delete(bot, message):
    """Delete file from database"""
    reply = message.reply_to_message
    if reply and reply.media:
        msg = await message.reply("Processing...⏳", quote=True)
    else:
        await message.reply('Reply to file with /delete which you want to delete', quote=True)
        return

    for file_type in ("document", "video", "audio"):
        media = getattr(reply, file_type, None)
        if media is not None:
            break
    else:
        await msg.edit('This is not supported file format')
        return

    file_id = unpack_new_file_id(media.file_id)

    result = await Media.collection.delete_one({'_id': file_id})
    if result.deleted_count:
        invalidate_media_cache()
        await msg.edit('File is successfully deleted from database')
        return

    file_name = re.sub(r"(_|\-|\.|\+)", " ", str(media.file_name))
    result = await Media.collection.delete_many({
        'file_name': file_name,
        'file_size': media.file_size,
        'mime_type': media.mime_type,
    })
    if result.deleted_count:
        invalidate_media_cache()
        await msg.edit('File is successfully deleted from database')
        return

    result = await Media.collection.delete_many({
        'file_name': media.file_name,
        'file_size': media.file_size,
        'mime_type': media.mime_type,
    })
    if result.deleted_count:
        invalidate_media_cache()
        await msg.edit('File is successfully deleted from database')
    else:
        await msg.edit('File not found in database')
