import asyncio
import html
import logging
import math

from pyrogram import Client, enums, filters
from pyrogram.errors import BadRequest, MessageNotModified, PeerIdInvalid, UserIsBlocked
from pyrogram.types import InlineKeyboardButton, InlineKeyboardMarkup

from Script import script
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
    DEL_INFO_ALERT,
    TTLCache,
    build_filter_rows,
    build_share_saved_url,
    check_verification,
    generate_file_buttons,
    get_bot_setting,
    get_size,
    get_spell_suggestions,
    get_token,
    is_maintenance_active,
    is_subscribed,
    parse_search_query,
    record_search_term,
    safe_delete,
    temp,
)

logger = logging.getLogger(__name__)
logger.setLevel(logging.ERROR)

PM_BUTTONS = TTLCache(maxsize=1000, ttl=900)
PM_SPELL_CHECK = TTLCache(maxsize=1000, ttl=900)
IGNORE_TEXTS = {"hi", "hello", "ok", "hmm", "thanks", "thank you", "good morning", "good night", "yes", "no", "lol"}


def _pm_delay_min() -> int:
    return max(1, int(get_bot_setting('DELETE_DELAY_MIN', 10) or 10))


def _pm_delay() -> int:
    return _pm_delay_min() * 60


def _build_pm_markup(files, key: str, user_id: int, offset: int, n_offset, total: int, quality=None, lang=None, menu=None):
    btn = generate_file_buttons(files, "pmfile", bool(get_bot_setting('SINGLE_BUTTON', True)))
    total_pages = max(1, math.ceil(int(total) / 10))
    current_page = (offset // 10) + 1
    nav_row = []
    if offset > 0:
        nav_row.append(InlineKeyboardButton("⏪ BACK", callback_data=f"pmnext_{user_id}_{key}_{max(0, offset - 10)}"))
    nav_row.append(InlineKeyboardButton(f"📃 {current_page} / {total_pages}", callback_data="pm_pages"))
    if str(n_offset).isdigit() and int(n_offset) > 0:
        nav_row.append(InlineKeyboardButton("NEXT ⏩", callback_data=f"pmnext_{user_id}_{key}_{n_offset}"))
    btn.append(nav_row)
    btn.extend(build_filter_rows(key, quality=quality, lang=lang, menu=menu))
    return InlineKeyboardMarkup(btn)


def _format_pm_caption(query_text: str, total: int, quality=None, lang=None) -> str:
    tags = []
    if quality:
        tags.append(quality.upper() if quality != "2160p" else "4K")
    if lang:
        tags.append(lang.upper())
    tag_str = f" · <code>{' | '.join(tags)}</code>" if tags else ""
    return f"<b>🔍 Results for:</b> <code>{html.escape(str(query_text))}</code>{tag_str}\n<i>Found <b>{total:,}</b> matching files</i>"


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
    if len(text) < 3 or text_lower.startswith(("!", ".", ",")) or text_lower in IGNORE_TEXTS or len(text) > 300:
        return
    if "http://" in text_lower or "https://" in text_lower or "t.me/" in text_lower or "telegram.me/" in text_lower:
        return

    parsed = parse_search_query(text)
    if not parsed["query"]:
        return

    if get_bot_setting('AUTO_DELETE', False):
        asyncio.create_task(safe_delete(message, _pm_delay()))
    await execute_pm_filter(client, message, parsed["query"])


async def execute_pm_filter(client, message, search, spoll_string=None):
    if not message.from_user:
        return
    user_id = message.from_user.id
    target_search = spoll_string if spoll_string else search
    record_search_term(target_search)

    files, offset, total_results = await get_search_results(target_search, offset=0, filter=True)
    if not files:
        if not spoll_string and get_bot_setting('SPELL_CHECK_REPLY', True):
            return await pm_spell_check_handler(client, message)
        return

    key = f"pm-{user_id}-{message.id}"
    PM_BUTTONS[key] = {"q": target_search, "quality": None, "lang": None, "req": user_id}
    markup = _build_pm_markup(files, key, user_id, 0, offset, total_results)
    result_msg = await client.send_message(
        chat_id=message.chat.id,
        text=_format_pm_caption(target_search, total_results),
        parse_mode=enums.ParseMode.HTML,
        reply_markup=markup,
        reply_to_message_id=message.id,
    )
    if get_bot_setting('AUTO_DELETE', False):
        asyncio.create_task(safe_delete(result_msg, _pm_delay()))


@Client.on_callback_query(filters.regex(r"^pmnext_"))
async def pm_next_page(bot, query):
    if not get_bot_setting('PM_FILTER_ON', PM_FILTER_ON) and query.from_user.id not in ADMINS:
        return await query.answer("PM Filter is currently disabled.", show_alert=True)
    parts = query.data.split("_")
    if len(parts) != 4:
        return await query.answer("Invalid navigation button.", show_alert=True)
    _, req, key, offset_str = parts
    if query.from_user.id != int(req):
        return await query.answer("This menu is locked to the original searcher.", show_alert=True)
    state = PM_BUTTONS.get(key)
    if not state:
        return await query.answer("Search session expired. Please search again.", show_alert=True)

    offset = int(offset_str) if offset_str.isdigit() else 0
    files, n_offset, total = await get_search_results(state["q"], offset=offset, quality=state["quality"], lang=state["lang"])
    if not files:
        return await query.answer("No more files found.")
    markup = _build_pm_markup(files, key, int(req), offset, n_offset, total, quality=state["quality"], lang=state["lang"])
    try:
        await query.edit_message_reply_markup(reply_markup=markup)
    except MessageNotModified:
        pass
    await query.answer()


@Client.on_callback_query(filters.regex(r"^(fmenu|fset)#"))
async def filter_bar_callback(client, query):
    # Shared by group menus (key doesn't start with pm-) and PM menus (key starts with pm-)
    parts = query.data.split("#", 2)
    if len(parts) != 3:
        return await query.answer()
    kind, val, key = parts
    is_pm = key.startswith("pm-")
    cache = PM_BUTTONS if is_pm else None
    if not is_pm:
        from plugins.filters.gm_filter import BUTTONS
        cache = BUTTONS
    state = cache.get(key)
    if not state:
        return await query.answer("Search session expired. Search again.", show_alert=True)
    if state.get("req") not in (0, query.from_user.id):
        return await query.answer("This is not your search menu!", show_alert=True)

    if kind == "fmenu":
        menu = None if state.get("menu") == val else val
        state["menu"] = menu
        cache[key] = state
        files, n_offset, total = await get_search_results(state["q"], offset=0, quality=state["quality"], lang=state["lang"])
        if is_pm:
            markup = _build_pm_markup(files, key, state["req"], 0, n_offset, total, state["quality"], state["lang"], menu=menu)
        else:
            from plugins.filters.gm_filter import build_gm_markup
            markup = build_gm_markup(files, key, state["req"], 0, n_offset, total, state["quality"], state["lang"], menu=menu)
        try:
            await query.edit_message_reply_markup(reply_markup=markup)
        except MessageNotModified:
            pass
        return await query.answer()

    # kind == "fset"
    new_q, new_l = state["quality"], state["lang"]
    if val == "clear":
        new_q, new_l = None, None
    elif val.startswith("q:"):
        picked = val.split(":", 1)[1]
        new_q = None if new_q == picked else picked
    elif val.startswith("l:"):
        picked = val.split(":", 1)[1]
        new_l = None if new_l == picked else picked

    files, n_offset, total = await get_search_results(state["q"], offset=0, quality=new_q, lang=new_l)
    if not files:
        return await query.answer("No files match that filter!", show_alert=True)

    state["quality"] = new_q
    state["lang"] = new_l
    state["menu"] = None
    cache[key] = state

    if is_pm:
        markup = _build_pm_markup(files, key, state["req"], 0, n_offset, total, new_q, new_l)
        cap = _format_pm_caption(state["q"], total, new_q, new_l)
    else:
        from plugins.filters.gm_filter import build_gm_markup, format_gm_caption
        markup = build_gm_markup(files, key, state["req"], 0, n_offset, total, new_q, new_l)
        cap = format_gm_caption(state["q"], total, new_q, new_l)
    try:
        await query.message.edit_text(cap, parse_mode=enums.ParseMode.HTML, reply_markup=markup)
    except MessageNotModified:
        pass
    await query.answer("Filter applied!")


@Client.on_callback_query(filters.regex(r"^pmfile#"))
async def pm_file_delivery(client, query):
    if is_maintenance_active(query.from_user.id):
        return await query.answer("🛠️ Bot is currently under maintenance.", show_alert=True)
    _, file_id = query.data.split("#", 1)
    user_id = query.from_user.id
    if AUTH_CHANNEL and not await is_subscribed(client, query):
        return await query.answer("Please join our updates channel first!", show_alert=True)

    files_ = await get_file_details(file_id)
    if not files_:
        return await query.answer('File no longer exists.', show_alert=True)
    f = files_[0]
    safe_title = html.escape(str(f.file_name))
    size = get_size(f.file_size)

    if get_bot_setting('IS_VERIFY', IS_VERIFY) and not await check_verification(client, query.from_user):
        token_url = await get_token(client, query.from_user, f"https://telegram.me/{temp.U_NAME}?start=", file_id)
        if not token_url:
            return await query.answer("Verification temporarily unavailable.", show_alert=True)
        verify_msg = await client.send_message(
            chat_id=user_id,
            text=script.VERIFY_MSG.format(a=query.from_user.mention),
            parse_mode=enums.ParseMode.HTML,
            reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton("✅ Verify Now", url=token_url), InlineKeyboardButton("❓ How To Verify", url=HOW_TO_VERIFY)]]),
        )
        if get_bot_setting('AUTO_DELETE', False):
            asyncio.create_task(safe_delete(verify_msg, _pm_delay()))
        return await query.answer("Verification required! Check PM.", show_alert=True)

    protect = bool(get_bot_setting('PROTECT_CONTENT', PROTECT_CONTENT))
    delay_min = _pm_delay_min()
    try:
        if FILE_CHANNEL:
            file_cap = script.CHANNEL_CAP.format(
                title=safe_title,
                size=size,
                mention=query.from_user.mention,
                delay=delay_min,
                source=html.escape(temp.B_NAME or "Bot"),
            )[:1024]
            share_url = build_share_saved_url(f.file_name, size, file_id, temp.U_NAME)
            file_send = await client.send_cached_media(
                chat_id=FILE_CHANNEL,
                file_id=file_id,
                caption=file_cap,
                protect_content=protect,
                parse_mode=enums.ParseMode.HTML,
                reply_markup=InlineKeyboardMarkup([
                    [InlineKeyboardButton("📤 Save to Saved Messages", url=share_url)],
                    [InlineKeyboardButton("📢 Updates", url=UPDATE_CHANNEL), InlineKeyboardButton("⏳ Why Auto-Delete?", callback_data="delinfo")],
                ]),
            )
            info_msg = await query.message.reply_text(
                script.FILE_MSG.format(query.from_user.mention, safe_title, size),
                parse_mode=enums.ParseMode.HTML,
                reply_markup=InlineKeyboardMarkup([
                    [InlineKeyboardButton('📥 Download Link', url=file_send.link)],
                    [InlineKeyboardButton("📤 Save to Saved Messages", url=share_url), InlineKeyboardButton("⚠️ Help", url=FILE_FORWARD)],
                ]),
            )
            await query.answer('File ready!')
            if get_bot_setting('AUTO_DELETE', False):
                asyncio.create_task(safe_delete(info_msg, _pm_delay()))
                asyncio.create_task(safe_delete(file_send, _pm_delay()))
        else:
            await client.send_cached_media(
                chat_id=user_id,
                file_id=file_id,
                caption=f"<b>📂 {safe_title}</b>\n<b>💾 Size:</b> <code>{size}</code>"[:1024],
                protect_content=protect,
                parse_mode=enums.ParseMode.HTML,
            )
            await query.answer('Sent to your PM!')
    except BadRequest as e:
        err_up = str(e).upper()
        if "FILE_ID_INVALID" in err_up or "MEDIA_EMPTY" in err_up:
            await delete_file_by_id(file_id)
            return await query.answer("File unavailable & removed from index.", show_alert=True)
        await query.answer(url=f"https://t.me/{temp.U_NAME}?start=pm_{file_id}")
    except (UserIsBlocked, PeerIdInvalid):
        await query.answer('Please unblock the bot first.', show_alert=True)


@Client.on_callback_query(filters.regex(r"^pmspolling#"))
async def pm_spellcheck_callback(bot, query):
    parts = query.data.split('#')
    if len(parts) != 3:
        return await query.answer("Invalid selection.", show_alert=True)
    _, user_id, movie_idx = parts
    if query.from_user.id != int(user_id):
        return await query.answer("This menu belongs to another user.", show_alert=True)
    if movie_idx == "close_pm_spell":
        return await safe_delete(query.message)
    movies = PM_SPELL_CHECK.get(query.message.id)
    if not movies:
        return await query.answer("Expired — please search again.", show_alert=True)
    idx = int(movie_idx)
    if idx < 0 or idx >= len(movies):
        return await query.answer("Invalid selection.", show_alert=True)
    await query.answer('Searching...')
    target_msg = query.message.reply_to_message
    await safe_delete(query.message)
    if target_msg:
        await execute_pm_filter(bot, target_msg, search=None, spoll_string=movies[idx])


@Client.on_callback_query(filters.regex(r"^(pm_pages|delinfo)$"))
async def pm_info_callbacks(bot, query):
    if query.data == "delinfo":
        return await query.answer(DEL_INFO_ALERT, show_alert=True)
    await query.answer()


async def pm_spell_check_handler(client, msg):
    if not msg.from_user:
        return
    movielist = await get_spell_suggestions(msg.text)
    if not movielist:
        err = await msg.reply("No matching titles found. Try <code>/request Movie Name</code>!", parse_mode=enums.ParseMode.HTML)
        asyncio.create_task(safe_delete(err, 10))
        return
    user = msg.from_user.id
    btn = [[InlineKeyboardButton(text=f"🔎 {movie}", callback_data=f"pmspolling#{user}#{idx}")] for idx, movie in enumerate(movielist)]
    btn.append([InlineKeyboardButton(text="✖ Close", callback_data=f'pmspolling#{user}#close_pm_spell')])
    reply_msg = await client.send_message(
        chat_id=msg.chat.id,
        text="<b>🤔 No exact match — did you mean:</b>",
        parse_mode=enums.ParseMode.HTML,
        reply_markup=InlineKeyboardMarkup(btn),
        reply_to_message_id=msg.id,
    )
    PM_SPELL_CHECK[reply_msg.id] = movielist
    if get_bot_setting('AUTO_DELETE', False):
        asyncio.create_task(safe_delete(reply_msg, _pm_delay()))
