import asyncio
import base64
import html
import logging
import os
import random
import re
import time
import uuid

from pyrogram import Client, enums, filters
from pyrogram.errors import BadRequest, PeerIdInvalid, UserIsBlocked
from pyrogram.errors.exceptions.bad_request_400 import MessageTooLong
from pyrogram.types import InlineKeyboardButton, InlineKeyboardMarkup

from Script import script
from database.ia_filterdb import (
    Media,
    delete_file_by_id,
    get_file_details,
    get_recent_files,
    invalidate_media_cache,
    unpack_new_file_id,
)
from database.users_chats_db import db
from info import (
    ADMINS,
    AUTH_CHANNEL,
    BOT_VERSION,
    CHANNELS,
    FILE_CHANNEL,
    FILE_FORWARD,
    HOW_TO_VERIFY,
    IS_VERIFY,
    LOG_CHANNEL,
    PICS,
    PROTECT_CONTENT,
    UPDATE_CHANNEL,
)
from utils import (
    STATS_CACHE,
    TTLCache,
    add_new_user,
    build_admin_info_text,
    build_home_screen,
    build_live_stats_text,
    check_token,
    check_verification,
    deliver_to_file_channel,
    get_bot_setting,
    get_force_sub_link,
    get_size,
    get_token,
    get_top_search_terms,
    get_verify_status,
    is_maintenance_active,
    is_subscribed,
    safe_delete,
    temp,
    verify_user,
)

logger = logging.getLogger(__name__)

PENDING_REQUESTS = TTLCache(maxsize=500, ttl=7 * 86400)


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


async def build_recent_payload(limit: int = 10):
    files = await get_recent_files(limit=limit)
    if not files:
        return "📭 <b>No indexed files found yet.</b>", InlineKeyboardMarkup([[InlineKeyboardButton("🏠 Home", callback_data="start")]])
    text = "<b>┏━━〔 🆕 𝗟𝗔𝗧𝗘𝗦𝗧 𝗔𝗗𝗗𝗘𝗗 〕━━┓</b>\n<i>Tap any file below to get it in PM:</i>\n<b>┗━━━━━━━━━━━━━━━━━━┛</b>"
    pre = "filep" if get_bot_setting("PROTECT_CONTENT", PROTECT_CONTENT) else "file"
    buttons = [
        [InlineKeyboardButton(f"[{get_size(f.file_size)}] {f.file_name}"[:60], callback_data=f"{pre}#{f.file_id}")]
        for f in files
    ]
    buttons.append([InlineKeyboardButton("🏠 Home", callback_data="start"), InlineKeyboardButton("✖ Close", callback_data="close_data")])
    return text, InlineKeyboardMarkup(buttons)


def build_top_payload(limit: int = 10):
    top = get_top_search_terms(limit=limit)
    if not top:
        return (
            "📊 <b>No search history recorded yet.</b>\n<i>Search any movie and check back soon!</i>",
            InlineKeyboardMarkup([[InlineKeyboardButton("🏠 Home", callback_data="start")]]),
        )
    lines = ["<b>┏━━〔 🔥 𝗧𝗢𝗣 𝗦𝗘𝗔𝗥𝗖𝗛𝗘𝗦 〕━━┓</b>"]
    for idx, (term, cnt) in enumerate(top, 1):
        lines.append(f"{idx}. <code>{html.escape(term)}</code> — <b>{cnt:,}</b>")
    lines.append("<b>┗━━━━━━━━━━━━━━━━━━┛</b>")
    markup = InlineKeyboardMarkup([[InlineKeyboardButton("🏠 Home", callback_data="start"), InlineKeyboardButton("✖ Close", callback_data="close_data")]])
    return "\n".join(lines), markup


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
    btn = InlineKeyboardMarkup([[InlineKeyboardButton('🏠 Home', callback_data='start'), InlineKeyboardButton('✖ Close', callback_data='close_data')]])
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
        f"🏷 <b>Version:</b> <code>v{BOT_VERSION}</code>",
        parse_mode=enums.ParseMode.HTML,
    )


@Client.on_message(filters.command("id") & filters.incoming)
async def id_cmd(client, message):
    lines = ["<b>🆔 Identifier Info</b>"]
    if message.from_user:
        lines.append(f"• <b>Your ID:</b> <code>{message.from_user.id}</code>")
    lines.append(f"• <b>Chat ID:</b> <code>{message.chat.id}</code> (<code>{message.chat.type.name}</code>)")
    reply = message.reply_to_message
    if reply:
        lines.append(f"• <b>Replied Msg ID:</b> <code>{reply.id}</code>")
        if reply.from_user:
            lines.append(f"• <b>Replied User ID:</b> <code>{reply.from_user.id}</code>")
        if reply.forward_from_chat:
            lines.append(f"• <b>Forwarded Chat ID:</b> <code>{reply.forward_from_chat.id}</code>")
    await message.reply_text("\n".join(lines), parse_mode=enums.ParseMode.HTML)


@Client.on_message(filters.command("recent") & filters.incoming)
async def recent_cmd(client, message):
    if message.from_user and (message.from_user.id in temp.BANNED_USERS or is_maintenance_active(message.from_user.id)):
        return
    text, markup = await build_recent_payload(10)
    await message.reply_text(text, parse_mode=enums.ParseMode.HTML, reply_markup=markup)


@Client.on_message(filters.command("top") & filters.incoming)
async def top_cmd(client, message):
    if message.from_user and (message.from_user.id in temp.BANNED_USERS or is_maintenance_active(message.from_user.id)):
        return
    text, markup = build_top_payload(10)
    await message.reply_text(text, parse_mode=enums.ParseMode.HTML, reply_markup=markup)


@Client.on_message(filters.command("request") & filters.incoming)
async def request_cmd(client, message):
    if not message.from_user or message.from_user.id in temp.BANNED_USERS or is_maintenance_active(message.from_user.id):
        return
    if len(message.text.split(None, 1)) < 2:
        return await message.reply_text("Usage: <code>/request Movie Name (Year)</code>", parse_mode=enums.ParseMode.HTML)

    req_text = message.text.split(None, 1)[1].strip()[:150]
    target_log = LOG_CHANNEL or (ADMINS[0] if ADMINS else None)
    if not target_log:
        return await message.reply_text("❌ Request channel is not configured yet.")

    req_id = uuid.uuid4().hex[:8]
    PENDING_REQUESTS[req_id] = {
        "user_id": message.from_user.id,
        "user_mention": message.from_user.mention,
        "title": req_text,
    }
    btn = InlineKeyboardMarkup([
        [
            InlineKeyboardButton("✅ Fulfilled", callback_data=f"req#done#{req_id}"),
            InlineKeyboardButton("❌ Unavailable", callback_data=f"req#no#{req_id}"),
        ]
    ])
    try:
        await client.send_message(
            chat_id=target_log,
            text=(
                "<b>#MovieRequest</b> 🎬\n\n"
                f"• <b>Title:</b> <code>{html.escape(req_text)}</code>\n"
                f"• <b>From:</b> {message.from_user.mention} (<code>{message.from_user.id}</code>)\n"
                f"• <b>Chat:</b> <code>{html.escape(message.chat.title or 'PM')}</code>"
            ),
            parse_mode=enums.ParseMode.HTML,
            reply_markup=btn,
        )
        await message.reply_text(
            f"✅ Request submitted for <code>{html.escape(req_text)}</code>!\nAdmins will notify you once reviewed.",
            parse_mode=enums.ParseMode.HTML,
        )
    except Exception as e:
        logger.warning(f"Failed sending request to log channel: {e}")
        await message.reply_text("❌ Could not submit request right now. Please try later.")


@Client.on_callback_query(filters.regex(r"^req#") & filters.user(ADMINS))
async def request_callback(client, query):
    parts = query.data.split("#", 2)
    if len(parts) != 3:
        return await query.answer()
    _, action, req_id = parts
    req = PENDING_REQUESTS.pop(req_id, None)
    if not req:
        return await query.answer("This request has expired or was already handled.", show_alert=True)

    admin_name = query.from_user.mention if query.from_user else "Admin"
    safe_title = html.escape(req["title"])
    if action == "done":
        log_line = f"✅ <b>Fulfilled</b> by {admin_name}"
        user_msg = f"🎉 <b>Request Fulfilled!</b>\n<code>{safe_title}</code> is now available — search for it now!"
    else:
        log_line = f"❌ <b>Marked Unavailable</b> by {admin_name}"
        user_msg = f"😔 <b>Request Update</b>\nSorry, <code>{safe_title}</code> is currently unavailable."

    await query.message.edit_text(
        f"<b>#MovieRequest</b>\n• <b>Title:</b> <code>{safe_title}</code>\n• <b>User:</b> {req['user_mention']}\n• {log_line}",
        parse_mode=enums.ParseMode.HTML,
    )
    try:
        await client.send_message(chat_id=req["user_id"], text=user_msg, parse_mode=enums.ParseMode.HTML)
    except Exception:
        pass
    await query.answer("Updated & user notified!")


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
    if data in ("subscribe", "error", "okay", "help"):
        caption, reply_markup = build_home_screen(message.from_user)
        await _send_home_reply(message, caption, reply_markup)
        return

    if AUTH_CHANNEL and not await is_subscribed(client, message):
        try:
            invite_link = await get_force_sub_link(client)
        except Exception as e:
            logger.error(f"ForceSub invite link error: {e}")
            return
        pre = 'checksubp' if data.startswith('filep_') else 'checksub'
        sub_file_id = data.split("_", 1)[1] if "_" in data else data
        btn = [
            [InlineKeyboardButton("📢 Join Updates Channel", url=invite_link)],
            [InlineKeyboardButton("✅ Claim Access", callback_data=f"{pre}#{sub_file_id}")],
        ]
        try:
            await client.send_message(
                chat_id=message.from_user.id,
                text=script.FORCE_SUB_TEXT,
                reply_markup=InlineKeyboardMarkup(btn),
                parse_mode=enums.ParseMode.HTML,
            )
        except (UserIsBlocked, PeerIdInvalid):
            await message.reply("Please start me in private chat first to access this file.")
        return

    if "_" in data:
        pre, file_id = data.split('_', 1)
    else:
        pre, file_id = "", data

    prefix = data.split("-", 1)[0]
    live_protect = (pre in ('filep', 'checksubp')) or bool(get_bot_setting('PROTECT_CONTENT', PROTECT_CONTENT))

    if prefix == "verify":
        parts = data.split("-", 3)
        if len(parts) < 4 or str(message.from_user.id) != str(parts[1]):
            return await message.reply_text("<b>Invalid or Expired Link!</b>", protect_content=live_protect, parse_mode=enums.ParseMode.HTML)
        _, _, token, fileid = parts
        if await check_token(client, message.from_user, token):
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
        return await message.reply_text("<b>Invalid or Expired Link!</b>", protect_content=live_protect, parse_mode=enums.ParseMode.HTML)

    if get_bot_setting('IS_VERIFY', IS_VERIFY) and not await check_verification(client, message.from_user):
        token_url = await get_token(client, message.from_user, f"https://telegram.me/{temp.U_NAME}?start=", file_id)
        if not token_url:
            return await message.reply_text("<b>Verification service is temporarily unavailable. Please try again shortly.</b>", parse_mode=enums.ParseMode.HTML)
        btn = [[
            InlineKeyboardButton("✅ Verify Now", url=token_url),
            InlineKeyboardButton("❓ How To Verify", url=HOW_TO_VERIFY),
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

    if not FILE_CHANNEL:
        return await message.reply("⚠️ File delivery channel is not configured. Files are never sent in bot PM.")

    delay_sec = max(1, int(get_bot_setting('DELETE_DELAY_MIN', 10) or 10)) * 60
    files_ = await get_file_details(file_id)
    if not files_:
        try:
            decoded_data = (base64.urlsafe_b64decode(data + "=" * (-len(data) % 4))).decode("ascii")
            dec_pre, decoded_file_id = decoded_data.split("_", 1)
            file_send = await deliver_to_file_channel(
                client,
                file_id=decoded_file_id,
                title="File",
                size="N/A",
                user_mention=message.from_user.mention,
                source_name=temp.B_NAME or "Bot",
                protect_content=(dec_pre == 'filep') or live_protect,
            )
            media = getattr(file_send, file_send.media.value, None) if file_send and file_send.media else None
            title = getattr(media, 'file_name', 'File') if media else 'File'
            size = get_size(getattr(media, 'file_size', 0)) if media else 'N/A'
            if media:
                try:
                    await file_send.edit_caption(
                        script.CHANNEL_CAP.format(
                            title=html.escape(str(title)),
                            size=size,
                            mention=message.from_user.mention,
                            delay=delay_sec // 60,
                            source=html.escape(temp.B_NAME or "Bot"),
                        )[:1024],
                        parse_mode=enums.ParseMode.HTML,
                    )
                except Exception:
                    pass
            info_msg = await message.reply_text(
                script.FILE_MSG.format(message.from_user.mention, html.escape(str(title)), size),
                parse_mode=enums.ParseMode.HTML,
                reply_markup=InlineKeyboardMarkup([
                    [InlineKeyboardButton('📥 Download Link', url=file_send.link)],
                    [InlineKeyboardButton("⚠️ Help", url=FILE_FORWARD)],
                ]),
            )
            if get_bot_setting('AUTO_DELETE', False):
                asyncio.create_task(safe_delete(info_msg, delay_sec))
            return
        except (UserIsBlocked, PeerIdInvalid):
            return await message.reply("Please start me in private chat first to receive links.")
        except Exception:
            return await message.reply('No such file exists.')

    f = files_[0]
    size = get_size(f.file_size)
    safe_title = html.escape(str(f.file_name))
    try:
        file_send = await deliver_to_file_channel(
            client,
            file_id=file_id,
            title=f.file_name,
            size=size,
            user_mention=message.from_user.mention,
            source_name=temp.B_NAME or "Bot",
            protect_content=live_protect,
        )
        info_msg = await message.reply_text(
            script.FILE_MSG.format(message.from_user.mention, safe_title, size),
            parse_mode=enums.ParseMode.HTML,
            reply_markup=InlineKeyboardMarkup([
                [InlineKeyboardButton('📥 Download Link', url=file_send.link)],
                [InlineKeyboardButton("⚠️ Help", url=FILE_FORWARD)],
            ]),
        )
        if get_bot_setting('AUTO_DELETE', False):
            asyncio.create_task(safe_delete(info_msg, delay_sec))
    except BadRequest as e:
        err_up = str(e).upper()
        if "FILE_ID_INVALID" in err_up or "MEDIA_EMPTY" in err_up:
            await delete_file_by_id(file_id)
            return await message.reply("This file is no longer available and was removed from the index.")
        logger.warning(f"Failed sending file {file_id} to FILE_CHANNEL: {e}")
        await message.reply("Unable to deliver file right now. Please try again shortly.")
    except (UserIsBlocked, PeerIdInvalid):
        await message.reply("Please start me in private chat first to receive links.")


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
        text = f"<b>✅ Status: Verified</b>\n• <b>Expires:</b> <code>{expire_date} {expire_time}</code>"
    else:
        text = f"<b>❌ Status: Not Verified</b>\n• <b>Expired on:</b> <code>{expire_date} {expire_time}</code>"
    await message.reply_text(text, parse_mode=enums.ParseMode.HTML)


@Client.on_message(filters.command('stats') & filters.user(ADMINS))
async def stats_cmd(bot, message):
    rju = await message.reply('Fetching stats...')
    await rju.edit(await build_live_stats_text(force_refresh=True), parse_mode=enums.ParseMode.HTML)


@Client.on_message(filters.command('admininfo') & filters.user(ADMINS))
async def admininfo_cmd(bot, message):
    rju = await message.reply('Gathering health telemetry...')
    await rju.edit(await build_admin_info_text(), parse_mode=enums.ParseMode.HTML)


@Client.on_message(filters.command('ban') & filters.private & filters.user(ADMINS))
async def ban_a_user(bot, message):
    if len(message.command) == 1:
        return await message.reply('Usage: <code>/ban &lt;user_id|@username&gt; [reason]</code>', parse_mode=enums.ParseMode.HTML)
    r = message.text.split(None, 2)
    target = int(r[1]) if r[1].lstrip("-").isdigit() else r[1]
    reason = r[2] if len(r) > 2 else "No reason provided"
    try:
        k = await bot.get_users(target)
    except PeerIdInvalid:
        return await message.reply("Invalid user — make sure I have interacted with them before.")
    except Exception as e:
        return await message.reply(f'Error: {e}')
    jar = await db.get_ban_status(k.id)
    if jar['is_banned']:
        return await message.reply(f"{k.mention} is already banned.\nReason: {jar['ban_reason']}")
    await db.ban_user(k.id, reason)
    temp.BANNED_USERS.add(k.id)
    STATS_CACHE.clear()
    await message.reply(f"🚫 Globally banned {k.mention} from using the bot.")


@Client.on_message(filters.command('unban') & filters.private & filters.user(ADMINS))
async def unban_a_user(bot, message):
    if len(message.command) == 1:
        return await message.reply('Usage: <code>/unban &lt;user_id|@username&gt;</code>', parse_mode=enums.ParseMode.HTML)
    r = message.text.split(None, 2)
    target = int(r[1]) if r[1].lstrip("-").isdigit() else r[1]
    try:
        k = await bot.get_users(target)
    except PeerIdInvalid:
        return await message.reply("Invalid user — make sure I have interacted with them before.")
    except Exception as e:
        return await message.reply(f'Error: {e}')
    jar = await db.get_ban_status(k.id)
    if not jar['is_banned']:
        return await message.reply(f"{k.mention} is not banned.")
    await db.remove_ban(k.id)
    temp.BANNED_USERS.discard(k.id)
    STATS_CACHE.clear()
    await message.reply(f"✅ Globally unbanned {k.mention}.")


@Client.on_message(filters.command('users') & filters.user(ADMINS))
async def list_users(bot, message):
    raju = await message.reply('Getting list of users...')
    users = await db.get_all_users()
    out = "<b>Users Saved In DB:</b>\n\n"
    plain_lines = ["Users Saved In DB:\n"]
    async for user in users:
        uid = user.get('id')
        name = html.escape(str(user.get('name', 'User')))
        banned_tag = " (Banned)" if user.get('ban_status', {}).get('is_banned') else ""
        out += f"<a href='tg://user?id={uid}'>{name}</a>{banned_tag}\n"
        plain_lines.append(f"{user.get('name', 'User')} [{uid}]{banned_tag}\n")
    try:
        await raju.edit_text(out, parse_mode=enums.ParseMode.HTML)
    except MessageTooLong:
        path = 'users.txt'
        try:
            with open(path, 'w+', encoding='utf-8') as outfile:
                outfile.writelines(plain_lines)
            await message.reply_document(path, caption="List Of Users")
        finally:
            if os.path.exists(path):
                os.remove(path)


@Client.on_message(filters.command('channel') & filters.user(ADMINS))
async def channel_info(bot, message):
    try:
        channels = CHANNELS if isinstance(CHANNELS, list) else [CHANNELS]
        if not channels:
            return await message.reply("No channels found in CHANNELS.")
        text = '<b>📑 Indexed Channels</b>\n'
        for channel in channels:
            chat = await bot.get_chat(channel)
            text += f'\n• <b>{html.escape(chat.title or chat.first_name or "Channel")}</b> (<code>{chat.id}</code>)'
            if chat.username:
                text += f' — @{chat.username}'
        text += f'\n\n<b>Total:</b> <code>{len(channels)}</code>'
        await message.reply(text, parse_mode=enums.ParseMode.HTML, disable_web_page_preview=True)
    except Exception as e:
        await message.reply(f"Error: {e}")


@Client.on_message(filters.command('logs') & filters.user(ADMINS))
async def log_file(bot, message):
    try:
        await message.reply_document('TelegramBot.log')
    except Exception as e:
        await message.reply(str(e))


@Client.on_message(filters.command('delete') & filters.user(ADMINS))
async def delete(bot, message):
    reply = message.reply_to_message
    if not (reply and reply.media):
        return await message.reply('Reply to a file with /delete to remove it from the database.', quote=True)
    msg = await message.reply("Processing...", quote=True)
    for file_type in ("document", "video", "audio"):
        media = getattr(reply, file_type, None)
        if media is not None:
            break
    else:
        return await msg.edit('Unsupported file format.')

    file_id = unpack_new_file_id(media.file_id)
    result = await Media.collection.delete_one({'_id': file_id})
    if result.deleted_count:
        invalidate_media_cache()
        return await msg.edit('✅ File deleted from database.')

    file_name = " ".join(re.sub(r"(_|\-|\.|\+)", " ", str(media.file_name)).split())
    result = await Media.collection.delete_many({'file_name': file_name, 'file_size': media.file_size, 'mime_type': media.mime_type})
    if result.deleted_count:
        invalidate_media_cache()
        return await msg.edit('✅ File deleted from database.')
    await msg.edit('File not found in database.')
