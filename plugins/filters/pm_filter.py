import asyncio
import html
import logging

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
    HOW_TO_VERIFY,
    IS_VERIFY,
    PM_FILTER_ON,
    PROTECT_CONTENT,
)
from utils import (
    DEL_INFO_ALERT,
    TTLCache,
    build_delivery_notice_markup,
    build_force_sub_markup,
    build_search_markup,
    check_verification,
    deliver_to_file_channel,
    format_search_caption,
    get_bot_setting,
    get_force_sub_link,
    get_size,
    get_spell_suggestions,
    get_token,
    is_maintenance_active,
    is_subscribed,
    parse_search_query,
    record_search_term,
    safe_delete,
    schedule_pm_auto_clean,
    schedule_pm_reply_clean,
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


def _build_pm_markup(files, key: str, user_id: int, offset: int, n_offset, total: int, quality=None, lang=None, menu=None, size=None):
    return build_search_markup(
        files,
        key=key,
        req=user_id,
        offset=offset,
        n_offset=n_offset,
        total=total,
        next_prefix="pmnext",
        file_prefix="pmfile",
        quality=quality,
        lang=lang,
        menu=menu,
        pages_cb="pm_pages",
        size=size,
    )


@Client.on_message(filters.private & filters.text & filters.incoming & ~filters.regex(r'^/'))
async def pm_filter_handler(client, message):
    if not message.from_user:
        return
    user_id = message.from_user.id
    if user_id in temp.BANNED_USERS:
        schedule_pm_auto_clean(message, delay=5)
        return
    if not get_bot_setting('PM_FILTER_ON', PM_FILTER_ON) and user_id not in ADMINS:
        schedule_pm_auto_clean(message, delay=5)
        return
    if is_maintenance_active(user_id):
        rep = await message.reply_text("🛠️ <b>Bot is currently under maintenance.</b>\nPlease try again later.", parse_mode=enums.ParseMode.HTML)
        schedule_pm_auto_clean(message, rep)
        return

    asyncio.create_task(db.track_user_activity(user_id, message.from_user.first_name or "User"))

    text = message.text.strip()
    text_lower = text.lower()
    if len(text) < 3 or text_lower.startswith(("!", ".", ",")) or text_lower in IGNORE_TEXTS or len(text) > 300:
        schedule_pm_auto_clean(message, delay=5)
        return
    if "http://" in text_lower or "https://" in text_lower or "t.me/" in text_lower or "telegram.me/" in text_lower:
        schedule_pm_auto_clean(message, delay=5)
        return

    parsed = parse_search_query(text)
    if not parsed["query"]:
        schedule_pm_auto_clean(message, delay=5)
        return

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
        schedule_pm_auto_clean(message, delay=10)
        return

    key = f"pm-{user_id}-{message.id}"
    PM_BUTTONS[key] = {
        "q": target_search,
        "quality": None,
        "size": None,
        "lang": None,
        "menu": None,
        "req": user_id,
        "offset": 0,
        "files": files,
        "n_offset": offset,
        "total": total_results,
    }
    markup = _build_pm_markup(files, key, user_id, 0, offset, total_results)
    result_msg = await client.send_message(
        chat_id=message.chat.id,
        text=format_search_caption(target_search, total_results),
        parse_mode=enums.ParseMode.HTML,
        reply_markup=markup,
        reply_to_message_id=message.id,
    )
    if user_id in ADMINS and get_bot_setting('AUTO_DELETE', False):
        asyncio.create_task(safe_delete(result_msg, _pm_delay()))
    else:
        schedule_pm_auto_clean(message, result_msg)


@Client.on_callback_query(filters.regex(r"^pmnext_"))
async def pm_next_page(bot, query):
    if not get_bot_setting('PM_FILTER_ON', PM_FILTER_ON) and query.from_user.id not in ADMINS:
        return await query.answer("PM Search is currently disabled.", show_alert=True)
    parts = query.data.split("_")
    if len(parts) != 4:
        return await query.answer("Invalid navigation button.", show_alert=True)
    _, req, key, offset_str = parts
    if query.from_user.id != int(req):
        return await query.answer("This search menu belongs to another user.", show_alert=True)
    state = PM_BUTTONS.get(key)
    if not state:
        return await query.answer("Search session expired. Please search again.", show_alert=True)

    offset = int(offset_str) if offset_str.isdigit() else 0
    files, n_offset, total = await get_search_results(
        state["q"],
        offset=offset,
        quality=state.get("quality"),
        size=state.get("size"),
        lang=state.get("lang"),
    )
    if not files:
        return await query.answer("No more files found.")
    state["offset"] = offset
    state["files"] = files
    state["n_offset"] = n_offset
    state["total"] = total
    PM_BUTTONS[key] = state
    markup = _build_pm_markup(
        files,
        key,
        int(req),
        offset,
        n_offset,
        total,
        quality=state.get("quality"),
        lang=state.get("lang"),
        menu=state.get("menu"),
        size=state.get("size"),
    )
    try:
        await query.edit_message_reply_markup(reply_markup=markup)
    except MessageNotModified:
        pass
    await query.answer()


@Client.on_callback_query(filters.regex(r"^(fmenu|fset)#"))
async def filter_bar_callback(client, query):
    """Shared Quality / Size / Language filter handler for both Group and PM menus."""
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

    def _markup_for(files_list, cur_off, n_off, tot, q, sz, lng, menu_val):
        if is_pm:
            return _build_pm_markup(files_list, key, state["req"], cur_off, n_off, tot, q, lng, menu=menu_val, size=sz)
        pre = 'filep' if get_bot_setting('PROTECT_CONTENT', PROTECT_CONTENT) else 'file'
        return build_search_markup(files_list, key, state["req"], cur_off, n_off, tot, "next", pre, q, lng, menu=menu_val, pages_cb="pages", size=sz)

    if kind == "fmenu":
        menu = None if state.get("menu") == val else val
        state["menu"] = menu
        cur_off = state.get("offset", 0)
        files = state.get("files")
        if files is not None:
            n_offset = state.get("n_offset", "")
            total = state.get("total", len(files))
        else:
            files, n_offset, total = await get_search_results(
                state["q"],
                offset=cur_off,
                quality=state.get("quality"),
                size=state.get("size"),
                lang=state.get("lang"),
            )
            state["files"] = files
            state["n_offset"] = n_offset
            state["total"] = total
        cache[key] = state
        markup = _markup_for(files, cur_off, n_offset, total, state.get("quality"), state.get("size"), state.get("lang"), menu)
        try:
            await query.edit_message_reply_markup(reply_markup=markup)
        except MessageNotModified:
            pass
        return await query.answer()

    new_q = state.get("quality")
    new_s = state.get("size")
    new_l = state.get("lang")
    if val == "clear":
        new_q, new_s, new_l = None, None, None
    elif val.startswith("q:"):
        picked = val.split(":", 1)[1]
        new_q = None if new_q == picked else picked
    elif val.startswith("s:"):
        picked = val.split(":", 1)[1]
        new_s = None if new_s == picked else picked
    elif val.startswith("l:"):
        picked = val.split(":", 1)[1]
        new_l = None if new_l == picked else picked

    files, n_offset, total = await get_search_results(state["q"], offset=0, quality=new_q, size=new_s, lang=new_l)
    if not files:
        return await query.answer("No files match that filter!", show_alert=True)

    state["quality"] = new_q
    state["size"] = new_s
    state["lang"] = new_l
    state["menu"] = None
    state["offset"] = 0
    state["files"] = files
    state["n_offset"] = n_offset
    state["total"] = total
    cache[key] = state

    markup = _markup_for(files, 0, n_offset, total, new_q, new_s, new_l, None)
    cap = format_search_caption(state["q"], total, new_q, new_l, size=new_s)
    try:
        await query.message.edit_text(cap, parse_mode=enums.ParseMode.HTML, reply_markup=markup)
    except MessageNotModified:
        pass
    await query.answer("Filters cleared!" if val == "clear" else f"Found {total:,} files!")


@Client.on_callback_query(filters.regex(r"^pmfile#"))
async def pm_file_delivery(client, query):
    if is_maintenance_active(query.from_user.id):
        return await query.answer("🛠️ Bot is currently under maintenance.", show_alert=True)
    _, file_id = query.data.split("#", 1)
    user_id = query.from_user.id
    protect = bool(get_bot_setting('PROTECT_CONTENT', PROTECT_CONTENT))

    if AUTH_CHANNEL and not await is_subscribed(client, query, force_refresh=True):
        try:
            invite_link = await get_force_sub_link(client)
            claim_pre = "checksubp" if protect else "checksub"
            lock_msg = await query.message.reply_text(
                text=script.FORCE_SUB_TEXT,
                reply_markup=build_force_sub_markup(invite_link, f"{claim_pre}#{file_id}"),
                parse_mode=enums.ParseMode.HTML,
            )
            schedule_pm_reply_clean(query.message.chat, user_id, lock_msg)
            return await query.answer("Join our updates channel first.")
        except Exception:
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
        row = [InlineKeyboardButton("✅ Verify Now", url=token_url)]
        if HOW_TO_VERIFY:
            row.append(InlineKeyboardButton("📖 How to Verify", url=HOW_TO_VERIFY))
        verify_msg = await client.send_message(
            chat_id=user_id,
            text=script.VERIFY_MSG.format(a=query.from_user.mention),
            parse_mode=enums.ParseMode.HTML,
            reply_markup=InlineKeyboardMarkup([row]),
        )
        if user_id in ADMINS and get_bot_setting('AUTO_DELETE', False):
            asyncio.create_task(safe_delete(verify_msg, _pm_delay()))
        else:
            schedule_pm_reply_clean(query.message.chat, user_id, verify_msg)
        return await query.answer("Verification required! Check below.", show_alert=True)

    if not FILE_CHANNEL:
        return await query.answer("File delivery channel is not configured. Files are never sent in bot PM.", show_alert=True)

    try:
        file_send = await deliver_to_file_channel(
            client,
            file_id=file_id,
            title=f.file_name,
            size=size,
            user_mention=query.from_user.mention,
            source_name=temp.B_NAME or "Bot",
            protect_content=protect,
        )
        info_msg = await query.message.reply_text(
            script.FILE_MSG.format(query.from_user.mention, safe_title, size),
            parse_mode=enums.ParseMode.HTML,
            reply_markup=build_delivery_notice_markup(file_send.link),
        )
        await query.answer('Ready in channel!')
        if user_id in ADMINS and get_bot_setting('AUTO_DELETE', False):
            asyncio.create_task(safe_delete(info_msg, _pm_delay()))
        else:
            schedule_pm_reply_clean(query.message.chat, user_id, info_msg)
    except BadRequest as e:
        err_up = str(e).upper()
        if "FILE_ID_INVALID" in err_up or "MEDIA_EMPTY" in err_up:
            await delete_file_by_id(file_id)
            return await query.answer("File unavailable & removed from index.", show_alert=True)
        await query.answer("Unable to deliver file right now. Please try again.", show_alert=True)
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
        err = await msg.reply("No matching titles found. Try <code>/request Movie Name</code>.", parse_mode=enums.ParseMode.HTML)
        schedule_pm_auto_clean(msg, err, delay=10)
        return
    user = msg.from_user.id
    btn = [[InlineKeyboardButton(text=f"🔎 {movie}", callback_data=f"pmspolling#{user}#{idx}")] for idx, movie in enumerate(movielist)]
    btn.append([InlineKeyboardButton(text="✕ Close", callback_data=f"pmspolling#{user}#close_pm_spell")])
    reply_msg = await client.send_message(
        chat_id=msg.chat.id,
        text="<b>🔍 Did you mean?</b>\n\n<blockquote>No exact match found. Select a close title below:</blockquote>",
        parse_mode=enums.ParseMode.HTML,
        reply_markup=InlineKeyboardMarkup(btn),
        reply_to_message_id=msg.id,
    )
    PM_SPELL_CHECK[reply_msg.id] = movielist
    if user in ADMINS and get_bot_setting('AUTO_DELETE', False):
        asyncio.create_task(safe_delete(reply_msg, _pm_delay()))
    else:
        schedule_pm_auto_clean(msg, reply_msg)
