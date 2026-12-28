import asyncio
import html
import logging
import math
import re

from pyrogram import Client, enums, filters
from pyrogram.enums import ChatMemberStatus
from pyrogram.errors import MessageNotModified, PeerIdInvalid, UserIsBlocked
from pyrogram.types import CallbackQuery, InlineKeyboardButton, InlineKeyboardMarkup

from Script import script
from database.ia_filterdb import get_file_details, get_search_results
from database.users_chats_db import db
from info import ADMINS, AUTH_CHANNEL, FILE_CHANNEL, FILE_FORWARD, HOW_TO_VERIFY, IS_VERIFY, UPDATE_CHANNEL
from utils import (
    LANGUAGE_ALERTS,
    TTLCache,
    check_verification,
    get_settings,
    get_size,
    get_spell_suggestions,
    get_token,
    is_subscribed,
    safe_delete,
    temp,
)

logger = logging.getLogger(__name__)
logger.setLevel(logging.ERROR)

BUTTONS = TTLCache(maxsize=2000, ttl=900)
SPELL_CHECK = TTLCache(maxsize=2000, ttl=900)
USER_SPAM_CACHE = TTLCache(maxsize=5000, ttl=600)
DELETE_DELAY = 600  # Auto-delete lifetime (10 minutes)

LINK_RE = re.compile(r"(https?://|t\.me/|telegram\.me/|telegram\.dog/|www\.)\S+", re.IGNORECASE)
IGNORE_TEXTS = {"hi", "hello", "ok", "hmm", "thanks", "thank you", "good morning", "good night", "yes", "no", "lol"}


async def is_admin(client: Client, chat_id: int, user_id: int) -> bool:
    """Fast check for administrative privileges."""
    if user_id in ADMINS:
        return True
    try:
        member = await client.get_chat_member(chat_id, user_id)
        return member.status in (ChatMemberStatus.ADMINISTRATOR, ChatMemberStatus.OWNER)
    except Exception:
        return False


def generate_file_buttons(files, pre, button_setting):
    """Generate a standardized inline keyboard layout for files."""
    if button_setting:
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


async def deliver_file(client, query, file_id, ident, settings):
    """Unified file delivery mechanism with force-sub and verification guards."""
    if AUTH_CHANNEL and not await is_subscribed(client, query):
        return await query.answer(
            "Please join our updates channel first to access this file!",
            show_alert=True,
        )

    files_ = await get_file_details(file_id)
    if not files_:
        return await query.answer('No such file exists.', show_alert=True)

    file = files_[0]
    title = file.file_name
    size = get_size(file.file_size)

    if IS_VERIFY and not await check_verification(client, query.from_user):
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
        try:
            verify_msg = await client.send_message(
                chat_id=query.from_user.id,
                text="<b>You are not verified!\nKindly verify to continue to get access for 12 hours!</b>",
                parse_mode=enums.ParseMode.HTML,
                reply_markup=InlineKeyboardMarkup(btn),
            )
            asyncio.create_task(safe_delete(verify_msg, DELETE_DELAY))
            return await query.answer("Verification required! Check private messages.", show_alert=True)
        except (UserIsBlocked, PeerIdInvalid):
            return await query.answer(url=f"https://t.me/{temp.U_NAME}?start={ident}_{file_id}")

    is_protected = ident in ("filep", "checksubp")
    safe_title = html.escape(str(title))
    safe_chat_title = html.escape(str(query.message.chat.title or temp.B_NAME))

    try:
        if FILE_CHANNEL:
            file_send = await client.send_cached_media(
                chat_id=FILE_CHANNEL,
                file_id=file_id,
                caption=script.CHANNEL_CAP.format(query.from_user.mention, safe_title, safe_chat_title),
                protect_content=is_protected,
                reply_markup=InlineKeyboardMarkup([
                    [InlineKeyboardButton("Update Channel", url=UPDATE_CHANNEL)],
                    [InlineKeyboardButton('Hindi', 'hin'), InlineKeyboardButton('Marathi', 'mar'), InlineKeyboardButton('Telugu', 'tel')],
                ]),
            )
            try:
                info_msg = await query.message.reply_text(
                    script.FILE_MSG.format(query.from_user.mention, safe_title, size),
                    parse_mode=enums.ParseMode.HTML,
                    reply_markup=InlineKeyboardMarkup([
                        [InlineKeyboardButton('📥 Download Link 📥', url=file_send.link)],
                        [InlineKeyboardButton("⚠️ Can't Access ❓ Click Here ⚠️", url=FILE_FORWARD)],
                    ]),
                )
                await query.answer('File routed to File Channel successfully!')
                asyncio.create_task(safe_delete(info_msg, DELETE_DELAY))
            except SlowmodeWait as e:
                if e.value <= 5:
                    await asyncio.sleep(e.value)
                    info_msg = await query.message.reply_text(
                        script.FILE_MSG.format(query.from_user.mention, safe_title, size),
                        parse_mode=enums.ParseMode.HTML,
                        reply_markup=InlineKeyboardMarkup([
                            [InlineKeyboardButton('📥 Download Link 📥', url=file_send.link)],
                            [InlineKeyboardButton("⚠️ Can't Access ❓ Click Here ⚠️", url=FILE_FORWARD)],
                        ]),
                    )
                    await query.answer('File routed to File Channel successfully!')
                    asyncio.create_task(safe_delete(info_msg, DELETE_DELAY))
                else:
                    await query.answer(url=file_send.link)
            asyncio.create_task(safe_delete(file_send, DELETE_DELAY))
        else:
            await client.send_cached_media(
                chat_id=query.from_user.id,
                file_id=file_id,
                caption=script.FILE_MSG.format(query.from_user.mention, safe_title, size),
                protect_content=is_protected,
                parse_mode=enums.ParseMode.HTML,
            )
            await query.answer('File sent to your private messages!')
    except (UserIsBlocked, PeerIdInvalid):
        await query.answer('Start/unblock the bot in private chat to receive your files!', show_alert=True)
    except Exception as e:
        logger.exception(e)
        await query.answer(url=f"https://t.me/{temp.U_NAME}?start={ident}_{file_id}")


@Client.on_message(filters.group & filters.incoming)
async def give_filter(client, message):
    if not message.from_user:
        return
    user_id = message.from_user.id
    chat_id = message.chat.id

    asyncio.create_task(db.track_user_activity(user_id, message.from_user.first_name or "User"))

    if not message.text:
        return

    text = message.text.strip()
    text_lower = text.lower()

    is_user_admin = await is_admin(client, chat_id, user_id)
    if not is_user_admin:
        # Block spammy external links and excessive repeats without deleting normal media/chat
        if LINK_RE.search(text) or len(text) > 300:
            return await safe_delete(message)

        cache_key = (chat_id, user_id)
        last_text, count = USER_SPAM_CACHE.get(cache_key) or (None, 0)
        if last_text == text_lower:
            count += 1
            USER_SPAM_CACHE[cache_key] = (text_lower, count)
            if count >= 3:
                return await safe_delete(message)
        else:
            USER_SPAM_CACHE[cache_key] = (text_lower, 1)

    if len(text_lower) < 3 or text_lower.startswith(("/", "!", ".", ",")):
        return

    if text_lower in IGNORE_TEXTS:
        return

    search = " ".join(re.sub(r'[^a-zA-Z0-9 ]', ' ', text_lower).split())
    if not search:
        return

    await auto_filter(client, message, search=search)


async def auto_filter(client, msg, spoll=False, search=None):
    if not spoll:
        message = msg
        settings = await get_settings(message.chat.id)
        query_text = search or message.text.strip().lower()
        files, offset, total_results = await get_search_results(query_text, offset=0, filter=True)
        if not files:
            if settings["spell_check"]:
                return await advantage_spell_chok(msg)
            return
    else:
        settings = await get_settings(msg.message.chat.id)
        message = msg.message.reply_to_message
        query_text, files, offset, total_results = spoll

    pre = 'filep' if settings['file_secure'] else 'file'
    btn = generate_file_buttons(files, pre, settings["button"])

    if offset != "":
        ref_id = message.id if message else msg.message.id
        key = f"{(message.chat.id if message else msg.message.chat.id)}-{ref_id}"
        BUTTONS[key] = query_text
        req = (message.from_user.id if message and message.from_user else 0)
        total_pages = math.ceil(int(total_results) / 10)
        btn.append([
            InlineKeyboardButton(text=f"📃 1 / {total_pages}", callback_data="pages"),
            InlineKeyboardButton(text="NEXT ⏩", callback_data=f"next_{req}_{key}_{offset}"),
        ])
    else:
        btn.append([InlineKeyboardButton(text="📃 Page 1 / 1", callback_data="pages")])

    cap = f"<b>✨ Here are the results for your query:</b> <code>{html.escape(str(query_text))}</code>"

    if not spoll:
        status_msg = await message.reply_text(
            cap,
            parse_mode=enums.ParseMode.HTML,
            reply_markup=InlineKeyboardMarkup(btn),
        )
        asyncio.create_task(safe_delete(message, DELETE_DELAY))
        asyncio.create_task(safe_delete(status_msg, DELETE_DELAY))
    else:
        status_msg = await msg.message.edit_text(
            cap,
            parse_mode=enums.ParseMode.HTML,
            reply_markup=InlineKeyboardMarkup(btn),
        )
        if message:
            asyncio.create_task(safe_delete(message, DELETE_DELAY))
        asyncio.create_task(safe_delete(status_msg, DELETE_DELAY))


@Client.on_callback_query(filters.regex(r"^next"))
async def next_page(bot, query):
    parts = query.data.split("_")
    if len(parts) != 4:
        return await query.answer("Invalid navigation button.", show_alert=True)
    _, req, key, offset = parts
    if int(req) not in (query.from_user.id, 0):
        return await query.answer("This is not your request menu!", show_alert=True)

    offset = int(offset) if offset.isdigit() else 0
    search = BUTTONS.get(key)
    if not search:
        return await query.answer("Session expired. Please request the movie name again.", show_alert=True)

    files, n_offset, total = await get_search_results(search, offset=offset, filter=True)
    if not files:
        return await query.answer("No more files found.")

    settings = await get_settings(query.message.chat.id)
    pre = 'filep' if settings['file_secure'] else 'file'
    btn = generate_file_buttons(files, pre, settings["button"])

    n_offset = int(n_offset) if str(n_offset).isdigit() else 0
    current_page = math.ceil(offset / 10) + 1
    total_pages = math.ceil(total / 10)

    nav_row = []
    if offset > 0:
        nav_row.append(InlineKeyboardButton("⏪ BACK", callback_data=f"next_{req}_{key}_{max(0, offset - 10)}"))
    nav_row.append(InlineKeyboardButton(f"📃 {current_page} / {total_pages}", callback_data="pages"))
    if n_offset > 0:
        nav_row.append(InlineKeyboardButton("NEXT ⏩", callback_data=f"next_{req}_{key}_{n_offset}"))
    btn.append(nav_row)

    try:
        await query.edit_message_reply_markup(reply_markup=InlineKeyboardMarkup(btn))
    except MessageNotModified:
        pass
    await query.answer()


@Client.on_callback_query(filters.regex(r"^spolling"))
async def advantage_spoll_choker(bot, query):
    parts = query.data.split('#')
    if len(parts) != 3:
        return await query.answer("Invalid selection.", show_alert=True)
    _, user, movie_idx = parts
    if int(user) != 0 and query.from_user.id != int(user):
        return await query.answer("This search belongs to another user.", show_alert=True)

    if movie_idx == "close_spellcheck":
        return await safe_delete(query.message)

    if not query.message.reply_to_message:
        return await query.answer("Original message was deleted. Please search again.", show_alert=True)

    movies = SPELL_CHECK.get(query.message.reply_to_message.id)
    if not movies:
        return await query.answer("This list has expired. Please type a new search.", show_alert=True)

    idx = int(movie_idx)
    if idx < 0 or idx >= len(movies):
        return await query.answer("Invalid selection.", show_alert=True)

    movie = movies[idx]
    await query.answer('Searching database...')

    files, offset, total_results = await get_search_results(movie, offset=0, filter=True)
    if files:
        await auto_filter(bot, query, spoll=(movie, files, offset, total_results))
    else:
        err_msg = await query.message.edit('The requested title does not match items in database.')
        asyncio.create_task(safe_delete(err_msg, 5))


@Client.on_callback_query(group=1)
async def cb_handler(client: Client, query: CallbackQuery):
    if query.data == "close_data":
        await safe_delete(query.message)
        return

    if query.data == "pages":
        await query.answer()
        return

    if query.data.startswith(("file", "checksub")):
        if "#" not in query.data:
            return await query.answer("Invalid button data.", show_alert=True)
        ident, file_id = query.data.split("#", 1)
        settings = await get_settings(query.message.chat.id)

        try:
            target_user = query.message.reply_to_message.from_user.id
        except Exception:
            target_user = query.from_user.id

        if settings.get('botpm') or AUTH_CHANNEL:
            if query.from_user.id != target_user:
                return await query.answer("This is not your movie choice. Submit your own request!", show_alert=True)

        await deliver_file(client, query, file_id, ident, settings)

    elif query.data in LANGUAGE_ALERTS:
        await query.answer(LANGUAGE_ALERTS[query.data], show_alert=True)

    elif query.data in ("start", "help", "about"):
        text_map = {
            "start": script.START_TXT.format(query.from_user.mention, temp.U_NAME, temp.B_NAME),
            "help": script.HELP_TXT.format(query.from_user.mention),
            "about": script.ABOUT_TXT.format(temp.B_NAME),
        }
        buttons_map = {
            "start": [
                [InlineKeyboardButton('➕ Add Me To Your Groups ➕', url=f'http://t.me/{temp.U_NAME}?startgroup=true')],
                [InlineKeyboardButton('ℹ️ Help', callback_data='help'), InlineKeyboardButton('😊 About', callback_data='about')],
            ],
            "help": [[InlineKeyboardButton('🏠 Home', callback_data='start'), InlineKeyboardButton('🔐 Close', callback_data='close_data')]],
            "about": [[InlineKeyboardButton('🏠 Home', callback_data='start'), InlineKeyboardButton('🔐 Close', callback_data='close_data')]],
        }
        try:
            await query.message.edit_text(
                text=text_map[query.data],
                reply_markup=InlineKeyboardMarkup(buttons_map[query.data]),
                parse_mode=enums.ParseMode.HTML,
            )
        except MessageNotModified:
            pass
        await query.answer()


async def advantage_spell_chok(msg):
    movielist = await get_spell_suggestions(msg.text)
    if not movielist:
        try:
            err = await msg.reply("No records matching spelling alternatives found.")
            asyncio.create_task(safe_delete(msg, DELETE_DELAY))
            asyncio.create_task(safe_delete(err, 8))
        except SlowmodeWait:
            pass
        return

    SPELL_CHECK[msg.id] = movielist
    user = msg.from_user.id if msg.from_user else 0

    btn = [[InlineKeyboardButton(text=movie, callback_data=f"spolling#{user}#{idx}")] for idx, movie in enumerate(movielist)]
    btn.append([InlineKeyboardButton(text="Close", callback_data=f'spolling#{user}#close_spellcheck')])

    try:
        spell_msg = await msg.reply(
            "I couldn't locate exact matches.\nDid you intend one of the following?",
            reply_markup=InlineKeyboardMarkup(btn),
        )
        asyncio.create_task(safe_delete(msg, DELETE_DELAY))
        asyncio.create_task(safe_delete(spell_msg, DELETE_DELAY))
    except SlowmodeWait:
        pass
