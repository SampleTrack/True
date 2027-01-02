import asyncio
import html
import logging
import re

from pyrogram import Client, enums, filters
from pyrogram.errors import BadRequest, MessageNotModified, PeerIdInvalid, SlowmodeWait, UserIsBlocked
from pyrogram.types import CallbackQuery, InlineKeyboardButton, InlineKeyboardMarkup

from Script import script
from database.ia_filterdb import delete_file_by_id, get_file_details, get_search_results
from database.users_chats_db import db
from info import ADMINS, AUTH_CHANNEL, BOT_VERSION, FILE_CHANNEL, HOW_TO_VERIFY, IS_VERIFY, PROTECT_CONTENT
from plugins.core.commands import build_recent_payload, build_top_payload
from utils import (
    TTLCache,
    build_admin_info_text,
    build_admin_settings_markup,
    build_admin_settings_text,
    build_delivery_notice_markup,
    build_force_sub_markup,
    build_home_screen,
    build_live_stats_text,
    build_search_markup,
    check_verification,
    deliver_to_file_channel,
    format_search_caption,
    get_bot_setting,
    get_force_sub_link,
    get_size,
    get_spell_suggestions,
    get_token,
    get_verify_status,
    is_chat_admin,
    is_maintenance_active,
    is_subscribed,
    parse_search_query,
    record_search_term,
    safe_delete,
    safe_edit_or_replace,
    schedule_pm_reply_clean,
    temp,
)

logger = logging.getLogger(__name__)
logger.setLevel(logging.ERROR)

BUTTONS = TTLCache(maxsize=2000, ttl=900)
SPELL_CHECK = TTLCache(maxsize=2000, ttl=900)
USER_SPAM_CACHE = TTLCache(maxsize=5000, ttl=600)

_BYPASS_COMMANDS = [
    "start", "help", "about", "ping", "id", "recent", "top", "request", "verification",
    "purge",
    "stats", "admininfo", "settings", "index",
    "ban", "tban", "unban", "mute", "tmute", "unmute",
    "pin", "unpin", "inkick", "dkick", "instatus", "ginfo",
    "disable", "enable", "invite", "leave", "users", "chats",
    "channel", "logs", "delete", "deleteall",
    "broadcast", "pinbroadcast", "grp_broadcast", "pin_grp_broadcast",
    "addpromo", "listpromo", "delpromo",
]

LINK_RE = re.compile(r"(https?://|t\.me/|telegram\.me/|telegram\.dog/|www\.)\S+", re.IGNORECASE)
MENTION_RE = re.compile(r"@[a-zA-Z0-9_]{3,}")
IGNORE_TEXTS = {"hi", "hello", "ok", "hmm", "thanks", "thank you", "good morning", "good night", "yes", "no", "lol"}


def _gm_delay_min() -> int:
    return max(1, int(get_bot_setting('DELETE_DELAY_MIN', 10) or 10))


def _gm_delay() -> int:
    return _gm_delay_min() * 60


def build_gm_markup(files, key: str, req: int, offset: int, n_offset, total: int, quality=None, lang=None, menu=None, size=None):
    pre = 'filep' if get_bot_setting('PROTECT_CONTENT', PROTECT_CONTENT) else 'file'
    return build_search_markup(
        files,
        key=key,
        req=req,
        offset=offset,
        n_offset=n_offset,
        total=total,
        next_prefix="next",
        file_prefix=pre,
        quality=quality,
        lang=lang,
        menu=menu,
        pages_cb="pages",
        size=size,
    )


async def deliver_file(client, query, file_id, ident):
    is_claim = ident in ("checksub", "checksubp")
    is_protected = ident in ("filep", "checksubp") or bool(get_bot_setting('PROTECT_CONTENT', PROTECT_CONTENT))

    if AUTH_CHANNEL and not await is_subscribed(client, query, force_refresh=True):
        if is_claim:
            return await query.answer("Please join our updates channel first, then tap Claim Access.", show_alert=True)
        in_pm = bool(query.message and query.message.chat.type == enums.ChatType.PRIVATE)
        if in_pm:
            try:
                invite_link = await get_force_sub_link(client)
                claim_pre = "checksubp" if is_protected else "checksub"
                lock_msg = await query.message.reply_text(
                    text=script.FORCE_SUB_TEXT,
                    reply_markup=build_force_sub_markup(invite_link, f"{claim_pre}#{file_id}"),
                    parse_mode=enums.ParseMode.HTML,
                )
                schedule_pm_reply_clean(query.message.chat, query.from_user.id, lock_msg)
                return await query.answer("Join our updates channel first.")
            except Exception:
                pass
        start_pre = "filep" if is_protected else "file"
        return await query.answer(url=f"https://t.me/{temp.U_NAME}?start={start_pre}_{file_id}")

    files_ = await get_file_details(file_id)
    if not files_:
        return await query.answer('No such file exists.', show_alert=True)

    f = files_[0]
    title = f.file_name
    size = get_size(f.file_size)

    if get_bot_setting('IS_VERIFY', IS_VERIFY) and not await check_verification(client, query.from_user):
        token_url = await get_token(client, query.from_user, f"https://telegram.me/{temp.U_NAME}?start=", file_id)
        if not token_url:
            return await query.answer("Verification service temporarily unavailable.", show_alert=True)
        row = [InlineKeyboardButton("✅ Verify Now", url=token_url)]
        if HOW_TO_VERIFY:
            row.append(InlineKeyboardButton("📖 How to Verify", url=HOW_TO_VERIFY))
        try:
            verify_msg = await client.send_message(
                chat_id=query.from_user.id,
                text=script.VERIFY_MSG.format(a=query.from_user.mention),
                parse_mode=enums.ParseMode.HTML,
                reply_markup=InlineKeyboardMarkup([row]),
            )
            if (query.from_user.id not in ADMINS) or get_bot_setting('AUTO_DELETE', False):
                asyncio.create_task(safe_delete(verify_msg, _gm_delay()))
            return await query.answer("Verification required! Check PM.", show_alert=True)
        except (UserIsBlocked, PeerIdInvalid):
            return await query.answer(url=f"https://t.me/{temp.U_NAME}?start={ident}_{file_id}")

    if get_bot_setting('P_TTI_SHOW_OFF', False) and query.message and query.message.chat.type != enums.ChatType.PRIVATE:
        start_pre = "filep" if is_protected else "file"
        return await query.answer(url=f"https://t.me/{temp.U_NAME}?start={start_pre}_{file_id}")

    if not FILE_CHANNEL:
        return await query.answer("File delivery channel is not configured. Files are never sent in bot PM.", show_alert=True)

    safe_title = html.escape(str(title))
    chat_title = str(query.message.chat.title or temp.B_NAME or "Bot")

    try:
        file_send = await deliver_to_file_channel(
            client,
            file_id=file_id,
            title=title,
            size=size,
            user_mention=query.from_user.mention,
            source_name=chat_title,
            protect_content=is_protected,
        )
        info_markup = build_delivery_notice_markup(file_send.link)
        try:
            info_msg = await query.message.reply_text(
                script.FILE_MSG.format(query.from_user.mention, safe_title, size),
                parse_mode=enums.ParseMode.HTML,
                reply_markup=info_markup,
            )
            await query.answer('Ready in channel!')
            if is_claim:
                asyncio.create_task(safe_delete(query.message))
            if query.from_user.id in ADMINS and get_bot_setting('AUTO_DELETE', False):
                asyncio.create_task(safe_delete(info_msg, _gm_delay()))
            elif get_bot_setting('AUTO_DELETE', False):
                asyncio.create_task(safe_delete(info_msg, _gm_delay()))
            else:
                schedule_pm_reply_clean(query.message.chat, query.from_user.id, info_msg)
        except SlowmodeWait as e:
            if e.value <= 5:
                await asyncio.sleep(e.value)
                info_msg = await query.message.reply_text(
                    script.FILE_MSG.format(query.from_user.mention, safe_title, size),
                    parse_mode=enums.ParseMode.HTML,
                    reply_markup=info_markup,
                )
                await query.answer('Ready in channel!')
                if is_claim:
                    asyncio.create_task(safe_delete(query.message))
                if get_bot_setting('AUTO_DELETE', False):
                    asyncio.create_task(safe_delete(info_msg, _gm_delay()))
                else:
                    schedule_pm_reply_clean(query.message.chat, query.from_user.id, info_msg)
            else:
                await query.answer(url=file_send.link)
    except BadRequest as e:
        err_up = str(e).upper()
        if "FILE_ID_INVALID" in err_up or "MEDIA_EMPTY" in err_up:
            await delete_file_by_id(file_id)
            return await query.answer("File unavailable & removed from index.", show_alert=True)
        await query.answer("Unable to deliver file right now. Please try again.", show_alert=True)
    except (UserIsBlocked, PeerIdInvalid):
        await query.answer('Start or unblock the bot in PM first!', show_alert=True)
    except Exception:
        await query.answer("Unable to deliver file right now. Please try again.", show_alert=True)


@Client.on_message(filters.group & filters.incoming & ~filters.service & ~filters.command(_BYPASS_COMMANDS), group=1)
async def give_filter(client, message):
    if not message.from_user:
        return
    user_id = message.from_user.id
    chat_id = message.chat.id
    if is_maintenance_active(user_id):
        return

    asyncio.create_task(db.track_user_activity(user_id, message.from_user.first_name or "User"))
    is_user_admin = await is_chat_admin(client, chat_id, user_id)
    group_auto_clean = bool(get_bot_setting('GROUP_AUTO_CLEAN', True))

    if not is_user_admin:
        if not message.text or message.forward_date or message.forward_from_chat:
            if group_auto_clean:
                await safe_delete(message)
            return
        text = message.text.strip()
        text_lower = text.lower()
        if (
            LINK_RE.search(text)
            or MENTION_RE.search(text)
            or len(text) < 3
            or len(text) > 300
            or text_lower.startswith(("!", ".", ",", "/"))
            or text_lower in IGNORE_TEXTS
        ):
            if group_auto_clean:
                await safe_delete(message)
            return
        cache_key = (chat_id, user_id)
        last_text, count = USER_SPAM_CACHE.get(cache_key) or (None, 0)
        if last_text == text_lower:
            count += 1
            USER_SPAM_CACHE[cache_key] = (text_lower, count)
            if count >= 3 and group_auto_clean:
                return await safe_delete(message)
        else:
            USER_SPAM_CACHE[cache_key] = (text_lower, 1)
        if group_auto_clean or get_bot_setting('AUTO_DELETE', False):
            asyncio.create_task(safe_delete(message, _gm_delay()))
    else:
        if not message.text:
            return
        text_lower = message.text.strip().lower()
        if len(text_lower) < 3 or text_lower.startswith(("/", "!", ".", ",")) or text_lower in IGNORE_TEXTS:
            return

    parsed = parse_search_query(text_lower)
    if not parsed["query"]:
        return
    await auto_filter(client, message, search=parsed["query"], is_user_admin=is_user_admin)


async def auto_filter(client, msg, spoll=False, search=None, is_user_admin: bool = False):
    if not spoll:
        message = msg
        query_text = search or message.text.strip().lower()
        record_search_term(query_text)
        files, offset, total_results = await get_search_results(query_text, offset=0, filter=True)
        if not files:
            if get_bot_setting('SPELL_CHECK_REPLY', True):
                return await advantage_spell_chok(msg, is_user_admin=is_user_admin)
            return
    else:
        message = msg.message.reply_to_message
        query_text, files, offset, total_results = spoll
        record_search_term(query_text)
        if message and message.from_user:
            is_user_admin = await is_chat_admin(client, message.chat.id, message.from_user.id)

    ref_id = message.id if message else msg.message.id
    chat_ref = message.chat.id if message else msg.message.chat.id
    key = f"{chat_ref}-{ref_id}"
    req = message.from_user.id if (message and message.from_user) else 0
    BUTTONS[key] = {
        "q": query_text,
        "quality": None,
        "size": None,
        "lang": None,
        "menu": None,
        "req": req,
        "offset": 0,
        "files": files,
        "n_offset": offset,
        "total": total_results,
    }

    markup = build_gm_markup(files, key, req, 0, offset, total_results)
    cap = format_search_caption(query_text, total_results)

    if not spoll:
        status_msg = await message.reply_text(cap, parse_mode=enums.ParseMode.HTML, reply_markup=markup)
    else:
        status_msg = await msg.message.edit_text(cap, parse_mode=enums.ParseMode.HTML, reply_markup=markup)

    if get_bot_setting('AUTO_DELETE', False):
        asyncio.create_task(safe_delete(status_msg, _gm_delay()))


@Client.on_callback_query(filters.regex(r"^next_"))
async def next_page(bot, query):
    parts = query.data.split("_")
    if len(parts) != 4:
        return await query.answer("Invalid navigation button.", show_alert=True)
    _, req, key, offset_str = parts
    if int(req) not in (query.from_user.id, 0):
        return await query.answer("This is not your search menu!", show_alert=True)
    state = BUTTONS.get(key)
    if not state:
        return await query.answer("Session expired. Search again.", show_alert=True)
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
    BUTTONS[key] = state
    markup = build_gm_markup(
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


@Client.on_callback_query(filters.regex(r"^spolling#"))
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
        return await query.answer("Original message was deleted.", show_alert=True)
    movies = SPELL_CHECK.get(query.message.reply_to_message.id)
    if not movies:
        return await query.answer("Expired — please search again.", show_alert=True)
    idx = int(movie_idx)
    if idx < 0 or idx >= len(movies):
        return await query.answer("Invalid selection.", show_alert=True)
    movie = movies[idx]
    await query.answer('Searching...')
    files, offset, total_results = await get_search_results(movie, offset=0, filter=True)
    if files:
        await auto_filter(bot, query, spoll=(movie, files, offset, total_results))
    else:
        err_msg = await query.message.edit('Title not found in database.')
        asyncio.create_task(safe_delete(err_msg, 5))


@Client.on_callback_query(
    filters.regex(r"^(file|filep|checksub|checksubp)#|^(close_data|pages|start|help|about|checksub_home|user_verify_status|user_recent|user_top|admin_stats|admin_settings|admin_cmds|admin_info)$"),
    group=1,
)
async def cb_handler(client: Client, query: CallbackQuery):
    if query.data == "close_data":
        return await safe_delete(query.message)
    if query.data == "pages":
        return await query.answer()
    if is_maintenance_active(query.from_user.id if query.from_user else None):
        return await query.answer("🛠️ Bot is under maintenance.", show_alert=True)

    if query.data == "checksub_home":
        if AUTH_CHANNEL and not await is_subscribed(client, query, force_refresh=True):
            return await query.answer("Please join our updates channel first!", show_alert=True)
        await safe_edit_or_replace(
            query.message,
            text=(
                "<b>✅ Channel Membership Verified</b>\n\n"
                "<blockquote>You have full access to inline search and channel downloads.</blockquote>"
            ),
            reply_markup=InlineKeyboardMarkup([
                [InlineKeyboardButton("🔍 Try Inline Search", switch_inline_query_current_chat=" ")],
                [InlineKeyboardButton("‹ Home", callback_data="start"), InlineKeyboardButton("✕ Close", callback_data="close_data")],
            ]),
            parse_mode=enums.ParseMode.HTML,
        )
        return await query.answer("Access unlocked!")

    if query.data.startswith(("file", "checksub")):
        if "#" not in query.data:
            return await query.answer("Invalid button data.", show_alert=True)
        ident, file_id = query.data.split("#", 1)
        try:
            target_user = query.message.reply_to_message.from_user.id
        except Exception:
            target_user = query.from_user.id
        if get_bot_setting('P_TTI_SHOW_OFF', False) or AUTH_CHANNEL:
            if query.from_user.id != target_user:
                return await query.answer("This is not your search menu!", show_alert=True)
        return await deliver_file(client, query, file_id, ident)

    nav_row = [InlineKeyboardButton("‹ Home", callback_data="start"), InlineKeyboardButton("✕ Close", callback_data="close_data")]
    if query.data == "start":
        text, markup = build_home_screen(query.from_user)
    elif query.data == "help":
        text = script.HELP_TXT.format(query.from_user.mention, temp.U_NAME)
        markup = InlineKeyboardMarkup([nav_row])
    elif query.data == "about":
        text = script.ABOUT_TXT.format(temp.B_NAME, BOT_VERSION)
        markup = InlineKeyboardMarkup([nav_row])
    elif query.data == "user_recent":
        text, markup = await build_recent_payload(10)
    elif query.data == "user_top":
        text, markup = build_top_payload(10)
    elif query.data == "user_verify_status":
        verify_status = await get_verify_status(query.from_user.id)
        exp = f"{verify_status.get('date', 'N/A')} {verify_status.get('time', 'N/A')}"
        if not get_bot_setting('IS_VERIFY', IS_VERIFY):
            text = "<b>🔐 Access Pass</b>\n\n<blockquote>Verification is currently <code>OFF</code> — all downloads are open.</blockquote>"
        elif await check_verification(client, query.from_user):
            text = f"<b>✅ Access Pass · Active</b>\n\n<blockquote>• <b>Expires:</b> <code>{exp}</code></blockquote>"
        else:
            text = f"<b>❌ Access Pass · Expired</b>\n\n<blockquote>• <b>Last Expired:</b> <code>{exp}</code></blockquote>"
        markup = InlineKeyboardMarkup([nav_row])
    elif query.data in ("admin_stats", "admin_settings", "admin_cmds", "admin_info"):
        if query.from_user.id not in ADMINS:
            return await query.answer("Admins only!", show_alert=True)
        admin_nav = [InlineKeyboardButton("‹ Admin Hub", callback_data="start"), InlineKeyboardButton("✕ Close", callback_data="close_data")]
        if query.data == "admin_settings":
            text, markup = build_admin_settings_text("search"), build_admin_settings_markup("search")
        elif query.data == "admin_cmds":
            text, markup = script.ADMIN_CMDS_TXT.format(version=BOT_VERSION), InlineKeyboardMarkup([admin_nav])
        elif query.data == "admin_info":
            text, markup = await build_admin_info_text(), InlineKeyboardMarkup([
                [InlineKeyboardButton("↺ Refresh", callback_data="admin_info"), InlineKeyboardButton("‹ Admin Hub", callback_data="start")],
                [InlineKeyboardButton("✕ Close", callback_data="close_data")],
            ])
        else:
            await query.answer("Loading live statistics...")
            text = await build_live_stats_text(force_refresh=True)
            markup = InlineKeyboardMarkup([
                [InlineKeyboardButton("↺ Refresh", callback_data="admin_stats"), InlineKeyboardButton("‹ Admin Hub", callback_data="start")],
                [InlineKeyboardButton("✕ Close", callback_data="close_data")],
            ])
    else:
        return

    await safe_edit_or_replace(
        query.message,
        text=text,
        reply_markup=markup,
        parse_mode=enums.ParseMode.HTML,
        disable_web_page_preview=True,
    )
    if query.data != "admin_stats":
        await query.answer()


async def advantage_spell_chok(msg, is_user_admin: bool = False):
    movielist = await get_spell_suggestions(msg.text)
    if not movielist:
        try:
            err = await msg.reply("No matching titles found. Try <code>/request Movie Name</code>.", parse_mode=enums.ParseMode.HTML)
            if get_bot_setting('AUTO_DELETE', False):
                asyncio.create_task(safe_delete(err, 10))
        except SlowmodeWait:
            pass
        return

    SPELL_CHECK[msg.id] = movielist
    user = msg.from_user.id if msg.from_user else 0
    btn = [[InlineKeyboardButton(text=f"🔎 {movie}", callback_data=f"spolling#{user}#{idx}")] for idx, movie in enumerate(movielist)]
    btn.append([InlineKeyboardButton(text="✕ Close", callback_data=f"spolling#{user}#close_spellcheck")])
    try:
        spell_msg = await msg.reply(
            "<b>🔍 Did you mean?</b>\n\n<blockquote>No exact match found. Select a close title below:</blockquote>",
            parse_mode=enums.ParseMode.HTML,
            reply_markup=InlineKeyboardMarkup(btn),
        )
        if get_bot_setting('AUTO_DELETE', False):
            asyncio.create_task(safe_delete(spell_msg, _gm_delay()))
            if not is_user_admin and get_bot_setting('GROUP_AUTO_CLEAN', True):
                asyncio.create_task(safe_delete(msg, _gm_delay()))
    except SlowmodeWait:
        pass
