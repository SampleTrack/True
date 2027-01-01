import asyncio
import html
import logging
import math
import re

from pyrogram import Client, enums, filters
from pyrogram.errors import BadRequest, MessageNotModified, PeerIdInvalid, SlowmodeWait, UserIsBlocked
from pyrogram.types import CallbackQuery, InlineKeyboardButton, InlineKeyboardMarkup

from Script import script
from database.ia_filterdb import delete_file_by_id, get_file_details, get_search_results
from database.users_chats_db import db
from info import ADMINS, AUTH_CHANNEL, BOT_VERSION, FILE_CHANNEL, FILE_FORWARD, HOW_TO_VERIFY, IS_VERIFY, UPDATE_CHANNEL
from plugins.admin.dbclean import _build_report
from plugins.core.commands import build_recent_payload, build_top_payload
from utils import (
    TTLCache,
    build_admin_info_text,
    build_admin_settings_markup,
    build_admin_settings_text,
    build_filter_rows,
    build_home_screen,
    build_live_stats_text,
    build_share_saved_url,
    check_verification,
    generate_file_buttons,
    get_bot_setting,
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
    temp,
)

logger = logging.getLogger(__name__)
logger.setLevel(logging.ERROR)

BUTTONS = TTLCache(maxsize=2000, ttl=900)
SPELL_CHECK = TTLCache(maxsize=2000, ttl=900)
USER_SPAM_CACHE = TTLCache(maxsize=5000, ttl=600)

_BYPASS_COMMANDS = [
    "start", "help", "about", "ping", "id", "recent", "top", "request", "verification",
    "cleangroup", "purge", "purgegroup", "cleanpm", "purgepm",
    "stats", "admininfo", "settings", "dbclean", "noaudio", "index",
    "ban", "tban", "unban", "mute", "tmute", "unmute",
    "pin", "unpin", "inkick", "dkick", "instatus", "ginfo",
    "disable", "enable", "invite", "leave", "users", "chats",
    "channel", "logs", "delete",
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


def build_gm_markup(files, key: str, req: int, offset: int, n_offset, total: int, quality=None, lang=None, menu=None):
    pre = 'filep' if get_bot_setting('PROTECT_CONTENT', False) else 'file'
    btn = generate_file_buttons(files, pre, bool(get_bot_setting('SINGLE_BUTTON', True)))
    total_pages = max(1, math.ceil(int(total) / 10))
    current_page = (offset // 10) + 1
    nav_row = []
    if offset > 0:
        nav_row.append(InlineKeyboardButton("⏪ BACK", callback_data=f"next_{req}_{key}_{max(0, offset - 10)}"))
    nav_row.append(InlineKeyboardButton(f"📃 {current_page} / {total_pages}", callback_data="pages"))
    if str(n_offset).isdigit() and int(n_offset) > 0:
        nav_row.append(InlineKeyboardButton("NEXT ⏩", callback_data=f"next_{req}_{key}_{n_offset}"))
    btn.append(nav_row)
    btn.extend(build_filter_rows(key, quality=quality, lang=lang, menu=menu))
    return InlineKeyboardMarkup(btn)


def format_gm_caption(query_text: str, total: int, quality=None, lang=None) -> str:
    tags = []
    if quality:
        tags.append(quality.upper() if quality != "2160p" else "4K")
    if lang:
        tags.append(lang.upper())
    tag_str = f" · <code>{' | '.join(tags)}</code>" if tags else ""
    return f"<b>🔍 Results for:</b> <code>{html.escape(str(query_text))}</code>{tag_str}\n<i>Found <b>{total:,}</b> matching files</i>"


async def deliver_file(client, query, file_id, ident):
    if AUTH_CHANNEL and not await is_subscribed(client, query):
        return await query.answer("Please join our updates channel first!", show_alert=True)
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
        try:
            verify_msg = await client.send_message(
                chat_id=query.from_user.id,
                text=script.VERIFY_MSG.format(a=query.from_user.mention),
                parse_mode=enums.ParseMode.HTML,
                reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton("✅ Verify Now", url=token_url), InlineKeyboardButton("❓ How To Verify", url=HOW_TO_VERIFY)]]),
            )
            if get_bot_setting('AUTO_DELETE', False):
                asyncio.create_task(safe_delete(verify_msg, _gm_delay()))
            return await query.answer("Verification required! Check PM.", show_alert=True)
        except (UserIsBlocked, PeerIdInvalid):
            return await query.answer(url=f"https://t.me/{temp.U_NAME}?start={ident}_{file_id}")

    if get_bot_setting('P_TTI_SHOW_OFF', False):
        return await query.answer(url=f"https://t.me/{temp.U_NAME}?start={ident}_{file_id}")

    is_protected = ident in ("filep", "checksubp") or bool(get_bot_setting('PROTECT_CONTENT', False))
    safe_title = html.escape(str(title))
    safe_chat_title = html.escape(str(query.message.chat.title or temp.B_NAME))
    delay_min = _gm_delay_min()

    try:
        if FILE_CHANNEL:
            file_cap = script.CHANNEL_CAP.format(
                title=safe_title,
                size=size,
                mention=query.from_user.mention,
                delay=delay_min,
                source=safe_chat_title,
            )[:1024]
            share_url = build_share_saved_url(title, size, file_id, temp.U_NAME)
            file_send = await client.send_cached_media(
                chat_id=FILE_CHANNEL,
                file_id=file_id,
                caption=file_cap,
                protect_content=is_protected,
                parse_mode=enums.ParseMode.HTML,
                reply_markup=InlineKeyboardMarkup([
                    [InlineKeyboardButton("📤 Save to Saved Messages", url=share_url)],
                    [InlineKeyboardButton("📢 Updates", url=UPDATE_CHANNEL), InlineKeyboardButton("⏳ Why Auto-Delete?", callback_data="delinfo")],
                ]),
            )
            info_markup = InlineKeyboardMarkup([
                [InlineKeyboardButton('📥 Download Link', url=file_send.link)],
                [InlineKeyboardButton("📤 Save to Saved Messages", url=share_url), InlineKeyboardButton("⚠️ Help", url=FILE_FORWARD)],
            ])
            try:
                info_msg = await query.message.reply_text(
                    script.FILE_MSG.format(query.from_user.mention, safe_title, size),
                    parse_mode=enums.ParseMode.HTML,
                    reply_markup=info_markup,
                )
                await query.answer('File ready!')
                if get_bot_setting('AUTO_DELETE', False):
                    asyncio.create_task(safe_delete(info_msg, _gm_delay()))
            except SlowmodeWait as e:
                if e.value <= 5:
                    await asyncio.sleep(e.value)
                    info_msg = await query.message.reply_text(
                        script.FILE_MSG.format(query.from_user.mention, safe_title, size),
                        parse_mode=enums.ParseMode.HTML,
                        reply_markup=info_markup,
                    )
                    await query.answer('File ready!')
                    if get_bot_setting('AUTO_DELETE', False):
                        asyncio.create_task(safe_delete(info_msg, _gm_delay()))
                else:
                    await query.answer(url=file_send.link)
            if get_bot_setting('AUTO_DELETE', False):
                asyncio.create_task(safe_delete(file_send, _gm_delay()))
        else:
            file_cap = script.FILE_MSG.format(query.from_user.mention, safe_title, size)[:1024]
            await client.send_cached_media(
                chat_id=query.from_user.id,
                file_id=file_id,
                caption=file_cap,
                protect_content=is_protected,
                parse_mode=enums.ParseMode.HTML,
            )
            await query.answer('File sent to your PM!')
    except BadRequest as e:
        err_up = str(e).upper()
        if "FILE_ID_INVALID" in err_up or "MEDIA_EMPTY" in err_up:
            await delete_file_by_id(file_id)
            return await query.answer("File unavailable & removed from index.", show_alert=True)
        await query.answer(url=f"https://t.me/{temp.U_NAME}?start={ident}_{file_id}")
    except (UserIsBlocked, PeerIdInvalid):
        await query.answer('Start/unblock the bot in PM first!', show_alert=True)
    except Exception:
        await query.answer(url=f"https://t.me/{temp.U_NAME}?start={ident}_{file_id}")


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
    BUTTONS[key] = {"q": query_text, "quality": None, "lang": None, "req": req}

    markup = build_gm_markup(files, key, req, 0, offset, total_results)
    cap = format_gm_caption(query_text, total_results)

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
        return await query.answer("This is not your request menu!", show_alert=True)
    state = BUTTONS.get(key)
    if not state:
        return await query.answer("Session expired. Search again.", show_alert=True)
    offset = int(offset_str) if offset_str.isdigit() else 0
    files, n_offset, total = await get_search_results(state["q"], offset=offset, quality=state["quality"], lang=state["lang"])
    if not files:
        return await query.answer("No more files found.")
    markup = build_gm_markup(files, key, int(req), offset, n_offset, total, quality=state["quality"], lang=state["lang"])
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
    filters.regex(r"^(file|filep|checksub|checksubp)#|^(close_data|pages|start|help|about|user_verify_status|user_recent|user_top|admin_stats|admin_settings|admin_cmds|admin_dbclean|admin_info)$"),
    group=1,
)
async def cb_handler(client: Client, query: CallbackQuery):
    if query.data == "close_data":
        return await safe_delete(query.message)
    if query.data == "pages":
        return await query.answer()
    if is_maintenance_active(query.from_user.id if query.from_user else None):
        return await query.answer("🛠️ Bot is under maintenance.", show_alert=True)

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
                return await query.answer("This is not your request menu!", show_alert=True)
        return await deliver_file(client, query, file_id, ident)

    if query.data == "start":
        text, markup = build_home_screen(query.from_user)
    elif query.data == "help":
        text = script.HELP_TXT.format(query.from_user.mention, temp.U_NAME)
        markup = InlineKeyboardMarkup([[InlineKeyboardButton('🏠 Home', callback_data='start'), InlineKeyboardButton('✖ Close', callback_data='close_data')]])
    elif query.data == "about":
        text = script.ABOUT_TXT.format(temp.B_NAME, BOT_VERSION)
        markup = InlineKeyboardMarkup([[InlineKeyboardButton('🏠 Home', callback_data='start'), InlineKeyboardButton('✖ Close', callback_data='close_data')]])
    elif query.data == "user_recent":
        text, markup = await build_recent_payload(10)
    elif query.data == "user_top":
        text, markup = build_top_payload(10)
    elif query.data == "user_verify_status":
        verify_status = await get_verify_status(query.from_user.id)
        exp = f"{verify_status.get('date', 'N/A')} {verify_status.get('time', 'N/A')}"
        if not get_bot_setting('IS_VERIFY', IS_VERIFY):
            text = "<b>🔐 Verification:</b> Currently <code>OFF</code> (free access)."
        elif await check_verification(client, query.from_user):
            text = f"<b>✅ Status: Verified</b>\n• <b>Expires:</b> <code>{exp}</code>"
        else:
            text = f"<b>❌ Status: Not Verified</b>\n• <b>Expired on:</b> <code>{exp}</code>"
        markup = InlineKeyboardMarkup([[InlineKeyboardButton('🏠 Home', callback_data='start'), InlineKeyboardButton('✖ Close', callback_data='close_data')]])
    elif query.data in ("admin_stats", "admin_settings", "admin_cmds", "admin_dbclean", "admin_info"):
        if query.from_user.id not in ADMINS:
            return await query.answer("Admins only!", show_alert=True)
        back_btns = [[InlineKeyboardButton('🏠 Admin Hub', callback_data='start'), InlineKeyboardButton('✖ Close', callback_data='close_data')]]
        if query.data == "admin_settings":
            text, markup = build_admin_settings_text(), build_admin_settings_markup()
        elif query.data == "admin_cmds":
            text, markup = script.ADMIN_CMDS_TXT.format(version=BOT_VERSION), InlineKeyboardMarkup(back_btns)
        elif query.data == "admin_info":
            text, markup = await build_admin_info_text(), InlineKeyboardMarkup([[InlineKeyboardButton('🔄 Refresh', callback_data='admin_info'), InlineKeyboardButton('🏠 Admin Hub', callback_data='start')]])
        elif query.data == "admin_dbclean":
            await query.answer("Scanning database...")
            text, markup = await _build_report()
        else:
            await query.answer("Fetching stats...")
            text = await build_live_stats_text(force_refresh=True)
            markup = InlineKeyboardMarkup([[InlineKeyboardButton('🔄 Refresh', callback_data='admin_stats'), InlineKeyboardButton('🏠 Admin Hub', callback_data='start')], [InlineKeyboardButton('✖ Close', callback_data='close_data')]])
    else:
        return

    await safe_edit_or_replace(
        query.message,
        text=text,
        reply_markup=markup,
        parse_mode=enums.ParseMode.HTML,
        disable_web_page_preview=True,
    )
    if query.data not in ("admin_stats", "admin_dbclean"):
        await query.answer()


async def advantage_spell_chok(msg, is_user_admin: bool = False):
    movielist = await get_spell_suggestions(msg.text)
    if not movielist:
        try:
            err = await msg.reply("No matching titles found. Try <code>/request Movie Name</code>!", parse_mode=enums.ParseMode.HTML)
            if get_bot_setting('AUTO_DELETE', False):
                asyncio.create_task(safe_delete(err, 10))
        except SlowmodeWait:
            pass
        return

    SPELL_CHECK[msg.id] = movielist
    user = msg.from_user.id if msg.from_user else 0
    btn = [[InlineKeyboardButton(text=f"🔎 {movie}", callback_data=f"spolling#{user}#{idx}")] for idx, movie in enumerate(movielist)]
    btn.append([InlineKeyboardButton(text="✖ Close", callback_data=f'spolling#{user}#close_spellcheck')])
    try:
        spell_msg = await msg.reply(
            "<b>🤔 No exact match — did you mean:</b>",
            parse_mode=enums.ParseMode.HTML,
            reply_markup=InlineKeyboardMarkup(btn),
        )
        if get_bot_setting('AUTO_DELETE', False):
            asyncio.create_task(safe_delete(spell_msg, _gm_delay()))
            if not is_user_admin and get_bot_setting('GROUP_AUTO_CLEAN', True):
                asyncio.create_task(safe_delete(msg, _gm_delay()))
    except SlowmodeWait:
        pass
