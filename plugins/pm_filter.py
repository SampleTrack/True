import asyncio
import html
import logging
import math

from pyrogram import Client, enums, filters
from pyrogram.errors import BadRequest, MessageNotModified, PeerIdInvalid, UserIsBlocked
from pyrogram.types import InlineKeyboardButton, InlineKeyboardMarkup

from database.ia_filterdb import delete_file_by_id, get_file_details, get_search_results
from database.users_chats_db import db
from info import (
    ADMINS,
    AUTH_CHANNEL,
    FILE_CHANNEL,
    FILE_FORWARD,
    HOW_TO_VERIFY,
    IS_VERIFY,
    PM_FILTER_ON,
    PROTECT_CONTENT,
    UPDATE_CHANNEL,
)
from utils import (
    LANGUAGE_ALERTS,
    TTLCache,
    check_verification,
    get_bot_setting,
    get_size,
    get_spell_suggestions,
    get_token,
    is_maintenance_active,
    is_subscribed,
    normalize_search_query,
    safe_delete,
    temp,
)

logger = logging.getLogger(__name__)
logger.setLevel(logging.ERROR)

PM_BUTTONS = TTLCache(maxsize=1000, ttl=900)
PM_SPELL_CHECK = TTLCache(maxsize=1000, ttl=900)

IGNORE_TEXTS = {"hi", "hello", "ok", "hmm", "thanks", "thank you", "good morning", "good night", "yes", "no", "lol"}


def _pm_delay() -> int:
    return max(1, int(get_bot_setting('DELETE_DELAY_MIN', 10) or 10)) * 60


def generate_pm_buttons(files, pre):
    """Generate a streamlined layout for PM file results."""
    if get_bot_setting('SINGLE_BUTTON', True):
        return [
            [InlineKeyboardButton(text=f"[{get_size(file.file_size)}] {file.file_name}", callback_data=f'{pre}#{file.file_id}')]
            for file in files
        ]
    return [
        [
            InlineKeyboardButton(text=f"{file.file_name}", callback_data=f'{pre}#{file.file_id}'),
            InlineKeyboardButton(text=get_size(file.file_size), callback_data=f'{pre}#{file.file_id}'),
        ]
        for file in files
    ]


@Client.on_message(filters.private & filters.text & filters.incoming & ~filters.regex(r'^/'))
async def pm_filter_handler(client, message):
    if not message.from_user:
        return
    user_id = message.from_user.id

    if user_id in temp.BANNED_USERS:
        return

    if not get_bot_setting('PM_FILTER_ON', PM_FILTER_ON) and user_id not in ADMINS:
        return

    if is_maintenance_active(user_id):
        return await message.reply_text("🛠️ <b>Bot is currently under maintenance.</b>\nPlease try again later.", parse_mode=enums.ParseMode.HTML)

    asyncio.create_task(db.track_user_activity(user_id, message.from_user.first_name or "User"))

    text = message.text.strip()
    text_lower = text.lower()

    if len(text) < 3 or text_lower.startswith(("!", ".", ",")):
        return

    if text_lower in IGNORE_TEXTS or len(text) > 300:
        return

    if "http://" in text_lower or "https://" in text_lower or "t.me/" in text_lower or "telegram.me/" in text_lower:
        return

    search = normalize_search_query(text_lower)
    if not search:
        return

    if get_bot_setting('AUTO_DELETE', False):
        asyncio.create_task(safe_delete(message, _pm_delay()))
    await execute_pm_filter(client, message, search)


async def execute_pm_filter(client, message, search, spoll_string=None):
    if not message.from_user:
        return
    user_id = message.from_user.id
    target_search = spoll_string if spoll_string else search

    files, offset, total_results = await get_search_results(target_search, offset=0, filter=True)

    if not files:
        if not spoll_string and get_bot_setting('SPELL_CHECK_REPLY', True):
            return await pm_spell_check_handler(client, message)
        return

    btn = generate_pm_buttons(files, "pmfile")

    if offset != "":
        key = f"pm-{user_id}-{message.id}"
        PM_BUTTONS[key] = target_search
        total_pages = math.ceil(int(total_results) / 10)
        btn.append([
            InlineKeyboardButton(text=f"📃 1 / {total_pages}", callback_data="pm_pages"),
            InlineKeyboardButton(text="NEXT ⏩", callback_data=f"pmnext_{user_id}_{key}_{offset}"),
        ])
    else:
        btn.append([InlineKeyboardButton(text="📃 Page 1 / 1", callback_data="pm_pages")])

    cap = f"<b>✨ PM Search Results for:</b> <code>{html.escape(str(target_search))}</code>"
    result_msg = await client.send_message(
        chat_id=message.chat.id,
        text=cap,
        parse_mode=enums.ParseMode.HTML,
        reply_markup=InlineKeyboardMarkup(btn),
        reply_to_message_id=message.id,
    )
    if get_bot_setting('AUTO_DELETE', False):
        asyncio.create_task(safe_delete(result_msg, _pm_delay()))


@Client.on_callback_query(filters.regex(r"^pmnext"))
async def pm_next_page(bot, query):
    if not get_bot_setting('PM_FILTER_ON', PM_FILTER_ON) and query.from_user.id not in ADMINS:
        return await query.answer("PM Filter is currently disabled.", show_alert=True)

    parts = query.data.split("_")
    if len(parts) != 4:
        return await query.answer("Invalid navigation button.", show_alert=True)
    _, req, key, offset = parts
    if query.from_user.id != int(req):
        return await query.answer("This menu is locked to the original searcher.", show_alert=True)

    offset = int(offset) if offset.isdigit() else 0
    search = PM_BUTTONS.get(key)
    if not search:
        return await query.answer("Search session expired. Please type the movie name again.", show_alert=True)

    files, n_offset, total = await get_search_results(search, offset=offset, filter=True)
    if not files:
        return await query.answer("No additional records found.")

    btn = generate_pm_buttons(files, "pmfile")
    n_offset = int(n_offset) if str(n_offset).isdigit() else 0
    current_page = math.ceil(offset / 10) + 1
    total_pages = math.ceil(total / 10)

    nav_row = []
    if offset > 0:
        nav_row.append(InlineKeyboardButton("⏪ BACK", callback_data=f"pmnext_{req}_{key}_{max(0, offset - 10)}"))
    nav_row.append(InlineKeyboardButton(f"📃 {current_page} / {total_pages}", callback_data="pm_pages"))
    if n_offset > 0:
        nav_row.append(InlineKeyboardButton("NEXT ⏩", callback_data=f"pmnext_{req}_{key}_{n_offset}"))
    btn.append(nav_row)

    try:
        await query.edit_message_reply_markup(reply_markup=InlineKeyboardMarkup(btn))
    except MessageNotModified:
        pass
    await query.answer()


@Client.on_callback_query(filters.regex(r"^pmfile"))
async def pm_file_delivery(client, query):
    if is_maintenance_active(query.from_user.id):
        return await query.answer("🛠️ Bot is currently under maintenance.", show_alert=True)
    if "#" not in query.data:
        return await query.answer("Invalid button data.", show_alert=True)
    _, file_id = query.data.split("#", 1)
    user_id = query.from_user.id

    if AUTH_CHANNEL and not await is_subscribed(client, query):
        return await query.answer(
            "Please join our updates channel first to access this file!",
            show_alert=True,
        )

    files_ = await get_file_details(file_id)
    if not files_:
        return await query.answer('Requested file records no longer exist.', show_alert=True)

    file = files_[0]
    title = file.file_name
    size = get_size(file.file_size)

    if get_bot_setting('IS_VERIFY', IS_VERIFY) and not await check_verification(client, query.from_user):
        token_url = await get_token(client, query.from_user, f"https://telegram.me/{temp.U_NAME}?start=", file_id)
        if not token_url:
            return await query.answer(
                "Verification service is temporarily unavailable. Please try again later.",
                show_alert=True,
            )
        btn = [[
            InlineKeyboardButton("Verify", url=token_url),
            InlineKeyboardButton("How To Verify", url=HOW_TO_VERIFY),
        ]]
        verify_msg = await client.send_message(
            chat_id=user_id,
            text="<b>You are not verified!\nKindly complete verification to access content for 12 hours.</b>",
            parse_mode=enums.ParseMode.HTML,
            reply_markup=InlineKeyboardMarkup(btn),
        )
        if get_bot_setting('AUTO_DELETE', False):
            asyncio.create_task(safe_delete(verify_msg, _pm_delay()))
        return await query.answer("Verification required! Complete check inside PM.", show_alert=True)

    safe_title = html.escape(str(title))
    protect = bool(get_bot_setting('PROTECT_CONTENT', PROTECT_CONTENT))
    try:
        if FILE_CHANNEL:
            file_send = await client.send_cached_media(
                chat_id=FILE_CHANNEL,
                file_id=file_id,
                caption=f"<b>File Name:</b> <code>{safe_title}</code>\n<b>Size:</b> {size}"[:1024],
                protect_content=protect,
                parse_mode=enums.ParseMode.HTML,
                reply_markup=InlineKeyboardMarkup([
                    [InlineKeyboardButton("Update Channel", url=UPDATE_CHANNEL)],
                    [InlineKeyboardButton('Hindi', 'pm_hin'), InlineKeyboardButton('Marathi', 'pm_mar'), InlineKeyboardButton('Telugu', 'pm_tel')],
                ]),
            )
            info_msg = await query.message.reply_text(
                f"<b>✅ File Processed Successfully!</b>\n\n<b>Title:</b> <code>{safe_title}</code>\n<b>Size:</b> {size}",
                parse_mode=enums.ParseMode.HTML,
                reply_markup=InlineKeyboardMarkup([
                    [InlineKeyboardButton('📥 Download Link 📥', url=file_send.link)],
                    [InlineKeyboardButton("⚠️ Can't Access ❓ Click Here ⚠️", url=FILE_FORWARD)],
                ]),
            )
            await query.answer('File delivered successfully!')
            if get_bot_setting('AUTO_DELETE', False):
                asyncio.create_task(safe_delete(info_msg, _pm_delay()))
                asyncio.create_task(safe_delete(file_send, _pm_delay()))
        else:
            await client.send_cached_media(
                chat_id=user_id,
                file_id=file_id,
                caption=f"<b>File Name:</b> <code>{safe_title}</code>\n<b>Size:</b> {size}"[:1024],
                protect_content=protect,
                parse_mode=enums.ParseMode.HTML,
            )
            await query.answer('File delivered successfully!')
    except BadRequest as e:
        err_up = str(e).upper()
        if "FILE_ID_INVALID" in err_up or "MEDIA_EMPTY" in err_up:
            await delete_file_by_id(file_id)
            return await query.answer("File is unavailable and removed from index.", show_alert=True)
        logger.exception(e)
        await query.answer(url=f"https://t.me/{temp.U_NAME}?start=pm_{file_id}")
    except (UserIsBlocked, PeerIdInvalid):
        await query.answer('Please unblock the bot to route media transfers.', show_alert=True)
    except Exception as e:
        logger.exception(e)
        await query.answer(url=f"https://t.me/{temp.U_NAME}?start=pm_{file_id}")


@Client.on_callback_query(filters.regex(r"^pmspolling"))
async def pm_spellcheck_callback(bot, query):
    parts = query.data.split('#')
    if len(parts) != 3:
        return await query.answer("Invalid selection.", show_alert=True)
    _, user_id, movie_idx = parts

    if query.from_user.id != int(user_id):
        return await query.answer("This menu is locked to another user configuration.", show_alert=True)

    if movie_idx == "close_pm_spell":
        return await safe_delete(query.message)

    movies = PM_SPELL_CHECK.get(query.message.id)
    if not movies:
        return await query.answer("This listing sequence has expired. Submit a new search text.", show_alert=True)

    idx = int(movie_idx)
    if idx < 0 or idx >= len(movies):
        return await query.answer("Invalid selection.", show_alert=True)

    selected_movie = movies[idx]
    await query.answer('Searching records...')

    target_msg = query.message.reply_to_message
    await safe_delete(query.message)

    if target_msg:
        await execute_pm_filter(bot, target_msg, search=None, spoll_string=selected_movie)


@Client.on_callback_query(filters.regex(r"^pm_"))
async def pm_language_alerts(bot, query):
    lang_key = query.data.removeprefix("pm_")
    if lang_key in LANGUAGE_ALERTS:
        await query.answer(LANGUAGE_ALERTS[lang_key], show_alert=True)
    elif query.data == "pm_pages":
        await query.answer()


async def pm_spell_check_handler(client, msg):
    if not msg.from_user:
        return
    movielist = await get_spell_suggestions(msg.text)
    if not movielist:
        err = await msg.reply("No records matching spelling permutations found locally.")
        asyncio.create_task(safe_delete(err, 8))
        return

    user = msg.from_user.id
    btn = [[InlineKeyboardButton(text=movie, callback_data=f"pmspolling#{user}#{idx}")] for idx, movie in enumerate(movielist)]
    btn.append([InlineKeyboardButton(text="Close", callback_data=f'pmspolling#{user}#close_pm_spell')])

    reply_msg = await client.send_message(
        chat_id=msg.chat.id,
        text="<b>I couldn't locate exact file matches. Did you mean one of the following variations?</b>",
        parse_mode=enums.ParseMode.HTML,
        reply_markup=InlineKeyboardMarkup(btn),
        reply_to_message_id=msg.id,
    )
    PM_SPELL_CHECK[reply_msg.id] = movielist
    if get_bot_setting('AUTO_DELETE', False):
        asyncio.create_task(safe_delete(reply_msg, _pm_delay()))
