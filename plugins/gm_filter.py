import asyncio
import html
import logging
import math
import re

from pyrogram import Client, enums, filters
from pyrogram.enums import ChatMemberStatus
from pyrogram.errors import (
    BadRequest,
    ChatAdminRequired,
    FloodWait,
    MessageDeleteForbidden,
    MessageNotModified,
    PeerIdInvalid,
    SlowmodeWait,
    UserIsBlocked,
)
from pyrogram.types import CallbackQuery, InlineKeyboardButton, InlineKeyboardMarkup

from Script import script
from database.ia_filterdb import delete_file_by_id, get_file_details, get_search_results
from database.users_chats_db import db
from info import ADMINS, AUTH_CHANNEL, BOT_VERSION, FILE_CHANNEL, FILE_FORWARD, HOW_TO_VERIFY, IS_VERIFY, UPDATE_CHANNEL
from plugins.dbclean import _build_report
from utils import (
    LANGUAGE_ALERTS,
    TTLCache,
    build_admin_settings_markup,
    build_admin_settings_text,
    build_home_screen,
    build_live_stats_text,
    check_verification,
    get_bot_setting,
    get_size,
    get_spell_suggestions,
    get_token,
    get_verify_status,
    is_maintenance_active,
    is_subscribed,
    normalize_search_query,
    safe_delete,
    temp,
)

logger = logging.getLogger(__name__)
logger.setLevel(logging.ERROR)

BUTTONS = TTLCache(maxsize=2000, ttl=900)
SPELL_CHECK = TTLCache(maxsize=2000, ttl=900)
USER_SPAM_CACHE = TTLCache(maxsize=5000, ttl=600)
ADMIN_CACHE = TTLCache(maxsize=1000, ttl=300)
CLEAN_GROUP_STOP = set()

_BYPASS_COMMANDS = [
    "start", "help", "about", "ping", "verification",
    "cleangroup", "purge", "purgegroup", "cleanpm", "purgepm",
    "stats", "settings", "dbclean", "noaudio", "index",
    "ban", "tban", "unban", "mute", "tmute", "unmute",
    "pin", "unpin", "inkick", "dkick", "instatus",
    "song", "mp3", "video", "mp4",
    "disable", "enable", "invite", "leave", "users", "chats",
    "channel", "logs", "delete",
    "broadcast", "pinbroadcast", "grp_broadcast", "pin_grp_broadcast",
    "addpromo", "listpromo", "delpromo",
]

LINK_RE = re.compile(r"(https?://|t\.me/|telegram\.me/|telegram\.dog/|www\.)\S+", re.IGNORECASE)
MENTION_RE = re.compile(r"@[a-zA-Z0-9_]{3,}")
IGNORE_TEXTS = {"hi", "hello", "ok", "hmm", "thanks", "thank you", "good morning", "good night", "yes", "no", "lol"}


def _gm_delay() -> int:
    return max(1, int(get_bot_setting('DELETE_DELAY_MIN', 10) or 10)) * 60


async def is_admin(client: Client, chat_id: int, user_id: int) -> bool:
    """Fast RAM-cached check for administrative privileges."""
    if user_id in ADMINS:
        return True
    key = (chat_id, user_id)
    cached = ADMIN_CACHE.get(key)
    if cached is not None:
        return cached
    try:
        member = await client.get_chat_member(chat_id, user_id)
        is_adm = member.status in (ChatMemberStatus.ADMINISTRATOR, ChatMemberStatus.OWNER)
        ADMIN_CACHE[key] = is_adm
        return is_adm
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


async def deliver_file(client, query, file_id, ident):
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
        try:
            verify_msg = await client.send_message(
                chat_id=query.from_user.id,
                text="<b>You are not verified!\nKindly verify to continue to get access for 12 hours!</b>",
                parse_mode=enums.ParseMode.HTML,
                reply_markup=InlineKeyboardMarkup(btn),
            )
            if get_bot_setting('AUTO_DELETE', False):
                asyncio.create_task(safe_delete(verify_msg, _gm_delay()))
            return await query.answer("Verification required! Check private messages.", show_alert=True)
        except (UserIsBlocked, PeerIdInvalid):
            return await query.answer(url=f"https://t.me/{temp.U_NAME}?start={ident}_{file_id}")

    if get_bot_setting('P_TTI_SHOW_OFF', False):
        return await query.answer(url=f"https://t.me/{temp.U_NAME}?start={ident}_{file_id}")

    is_protected = ident in ("filep", "checksubp") or bool(get_bot_setting('PROTECT_CONTENT', False))
    safe_title = html.escape(str(title))
    safe_chat_title = html.escape(str(query.message.chat.title or temp.B_NAME))

    try:
        if FILE_CHANNEL:
            file_cap = script.CHANNEL_CAP.format(query.from_user.mention, safe_title, safe_chat_title)[:1024]
            file_send = await client.send_cached_media(
                chat_id=FILE_CHANNEL,
                file_id=file_id,
                caption=file_cap,
                protect_content=is_protected,
                parse_mode=enums.ParseMode.HTML,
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
                if get_bot_setting('AUTO_DELETE', False):
                    asyncio.create_task(safe_delete(info_msg, _gm_delay()))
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
            await query.answer('File sent to your private messages!')
    except BadRequest as e:
        err_up = str(e).upper()
        if "FILE_ID_INVALID" in err_up or "MEDIA_EMPTY" in err_up:
            await delete_file_by_id(file_id)
            return await query.answer("File is unavailable and removed from index.", show_alert=True)
        logger.exception(e)
        await query.answer(url=f"https://t.me/{temp.U_NAME}?start={ident}_{file_id}")
    except (UserIsBlocked, PeerIdInvalid):
        await query.answer('Start/unblock the bot in private chat to receive your files!', show_alert=True)
    except Exception as e:
        logger.exception(e)
        await query.answer(url=f"https://t.me/{temp.U_NAME}?start={ident}_{file_id}")


async def _bot_can_delete(client: Client, chat_id: int) -> bool:
    """Verify the bot itself has Delete Messages admin permission in the group."""
    try:
        me = await client.get_chat_member(chat_id, temp.ME)
        if me.status == ChatMemberStatus.OWNER:
            return True
        if me.status == ChatMemberStatus.ADMINISTRATOR and me.privileges and me.privileges.can_delete_messages:
            return True
        return False
    except Exception:
        return False


async def _run_group_purge(client: Client, chat_id: int, start_id: int, end_id: int, status_msg, auto_delete_status: bool = True):
    """Delete messages in batches of 100 from end_id down to start_id."""
    if not await _bot_can_delete(client, chat_id):
        try:
            await status_msg.edit_text(
                "❌ <b>Cannot clean group:</b> I need the <b>Delete Messages</b> admin permission!",
                parse_mode=enums.ParseMode.HTML,
            )
            if auto_delete_status:
                asyncio.create_task(safe_delete(status_msg, 8))
        except Exception:
            pass
        return

    CLEAN_GROUP_STOP.discard(chat_id)
    deleted_total = 0
    last_error = None
    current_end = end_id
    stop_markup = InlineKeyboardMarkup([[InlineKeyboardButton("🛑 Stop", callback_data=f"cg_stop#{chat_id}")]])

    while current_end >= start_id:
        if chat_id in CLEAN_GROUP_STOP:
            CLEAN_GROUP_STOP.discard(chat_id)
            try:
                await status_msg.edit_text(
                    f"🛑 Cleanup stopped. Deleted <code>{deleted_total:,}</code> messages in <code>{chat_id}</code>.",
                    parse_mode=enums.ParseMode.HTML,
                )
                if auto_delete_status:
                    asyncio.create_task(safe_delete(status_msg, 6))
            except Exception:
                pass
            return

        batch_start = max(start_id, current_end - 99)
        ids = [mid for mid in range(batch_start, current_end + 1) if (status_msg.chat.id != chat_id or mid != status_msg.id)]
        if ids:
            try:
                res = await client.delete_messages(chat_id, ids)
                deleted_total += res if isinstance(res, int) else len(ids)
            except FloodWait as e:
                await asyncio.sleep(e.value)
                continue
            except ChatAdminRequired as e:
                last_error = "Bot lacks Delete Messages admin permission."
                logger.warning(f"/cleangroup ChatAdminRequired in {chat_id}: {e}")
                break
            except MessageDeleteForbidden as e:
                last_error = "Telegram blocked deleting some messages (older than 48h in a basic group or protected messages)."
                logger.warning(f"/cleangroup MessageDeleteForbidden in {chat_id}: {e}")
            except Exception as e:
                last_error = str(e)
                logger.warning(f"/cleangroup error in {chat_id}: {e}")

        current_end = batch_start - 1
        if (end_id - current_end) % 500 == 0 and current_end >= start_id:
            try:
                await status_msg.edit_text(
                    f"🧹 Cleaning group <code>{chat_id}</code>...\n• Deleted: <code>{deleted_total:,}</code>\n• Remaining IDs: <code>{current_end:,}</code>",
                    parse_mode=enums.ParseMode.HTML,
                    reply_markup=stop_markup,
                )
            except Exception:
                pass
        await asyncio.sleep(0.2)

    summary = f"✅ <b>Group cleaned!</b>\n• Group: <code>{chat_id}</code>\n• Deleted: <code>{deleted_total:,}</code>\n• Range: <code>{start_id:,}</code> → <code>{end_id:,}</code>"
    if last_error:
        summary += f"\n⚠️ <b>Note:</b> <code>{html.escape(last_error)}</code>"
    try:
        await status_msg.edit_text(summary, parse_mode=enums.ParseMode.HTML)
        if auto_delete_status:
            asyncio.create_task(safe_delete(status_msg, 8))
    except Exception:
        pass


@Client.on_message(filters.command(["cleangroup", "purge", "purgegroup"]) & filters.private & filters.user(ADMINS))
async def clean_group_pm_command(client, message):
    if len(message.command) < 2:
        return await message.reply_text(
            "<b>🧹 Remote Group Purge (via PM)</b>\n\n"
            "Usage:\n"
            "• <code>/cleangroup &lt;group_id&gt;</code> — Choose 1 → Latest or Last 500\n"
            "• <code>/cleangroup &lt;group_id&gt; all</code> — Start 1 → Latest immediately",
            parse_mode=enums.ParseMode.HTML,
        )

    raw_chat = message.command[1]
    try:
        target_chat_id = int(raw_chat)
    except ValueError:
        return await message.reply_text("❌ Give a valid numeric group ID (e.g. <code>-1001234567890</code>).", parse_mode=enums.ParseMode.HTML)

    if not await _bot_can_delete(client, target_chat_id):
        return await message.reply_text(
            f"❌ I need the <b>Delete Messages</b> admin permission in <code>{target_chat_id}</code>!",
            parse_mode=enums.ParseMode.HTML,
        )

    try:
        probe = await client.send_message(target_chat_id, "🧹")
        latest_id = probe.id
        await safe_delete(probe)
    except Exception as e:
        return await message.reply_text(f"❌ Could not access group <code>{target_chat_id}</code>: <code>{html.escape(str(e))}</code>", parse_mode=enums.ParseMode.HTML)

    if len(message.command) > 2 and message.command[2].lower() == "all":
        status_msg = await message.reply_text(
            f"🧹 Cleaning group <code>{target_chat_id}</code> (1 → {latest_id:,})...",
            parse_mode=enums.ParseMode.HTML,
        )
        await _run_group_purge(client, target_chat_id, 1, latest_id, status_msg, auto_delete_status=False)
        return

    last_500 = max(1, latest_id - 500)
    btn = InlineKeyboardMarkup([
        [InlineKeyboardButton("🗑 Clean 1 → Latest (All)", callback_data=f"cg_remote#1#{latest_id}#{target_chat_id}")],
        [InlineKeyboardButton("🧹 Clean Last 500 Msgs", callback_data=f"cg_remote#{last_500}#{latest_id}#{target_chat_id}")],
        [InlineKeyboardButton("❌ Cancel", callback_data="cg_cancel")],
    ])
    await message.reply_text(
        f"<b>🧹 Clean Group via PM</b>\n\n• <b>Group ID:</b> <code>{target_chat_id}</code>\n• <b>Latest Msg ID:</b> <code>{latest_id:,}</code>\n\nSelect range to delete:",
        parse_mode=enums.ParseMode.HTML,
        reply_markup=btn,
    )


@Client.on_message(filters.command(["cleangroup", "purge"]) & filters.group)
async def clean_group_command(client, message):
    if not message.from_user or not await is_admin(client, message.chat.id, message.from_user.id):
        return await safe_delete(message)

    if not await _bot_can_delete(client, message.chat.id):
        err = await message.reply_text("❌ I need the <b>Delete Messages</b> admin permission to clean this group!", parse_mode=enums.ParseMode.HTML)
        asyncio.create_task(safe_delete(err, 8))
        return

    if message.reply_to_message:
        start_id = message.reply_to_message.id
        status_msg = await message.reply_text("🧹 Cleaning messages...", parse_mode=enums.ParseMode.HTML)
        await _run_group_purge(client, message.chat.id, start_id, message.id, status_msg)
        return

    if len(message.command) > 1 and message.command[1].lower() == "all":
        status_msg = await message.reply_text("🧹 Cleaning messages 1 → Latest...", parse_mode=enums.ParseMode.HTML)
        await _run_group_purge(client, message.chat.id, 1, message.id, status_msg)
        return

    last_500 = max(1, message.id - 500)
    btn = InlineKeyboardMarkup([
        [InlineKeyboardButton("🗑 Clean 1 → Latest (All)", callback_data=f"cg_run#1#{message.id}")],
        [InlineKeyboardButton("🧹 Clean Last 500 Msgs", callback_data=f"cg_run#{last_500}#{message.id}")],
        [InlineKeyboardButton("❌ Cancel", callback_data="cg_cancel")],
    ])
    await message.reply_text(
        "<b>🧹 Clean Group Messages</b>\n\nChoose how many messages to delete (or reply to a message with <code>/cleangroup</code>):",
        parse_mode=enums.ParseMode.HTML,
        reply_markup=btn,
    )
    await safe_delete(message)


@Client.on_callback_query(filters.regex(r"^cg_"))
async def clean_group_callback(client, query):
    is_private = query.message.chat.type == enums.ChatType.PRIVATE
    if not query.from_user:
        return
    if is_private:
        if query.from_user.id not in ADMINS:
            return await query.answer("Admins only!", show_alert=True)
    elif not await is_admin(client, query.message.chat.id, query.from_user.id):
        return await query.answer("Admins only!", show_alert=True)

    if query.data == "cg_cancel":
        await safe_delete(query.message)
        return await query.answer("Cancelled.")

    if query.data.startswith("cg_stop#"):
        chat_id = int(query.data.split("#", 1)[1])
        CLEAN_GROUP_STOP.add(chat_id)
        return await query.answer("Stopping cleanup...")

    if query.data.startswith("cg_run#"):
        parts = query.data.split("#")
        if len(parts) != 3:
            return await query.answer()
        start_id, end_id = int(parts[1]), int(parts[2])
        await query.answer("Cleaning started...")
        await query.message.edit_text(
            f"🧹 Cleaning messages <code>{start_id:,}</code> → <code>{end_id:,}</code>...",
            parse_mode=enums.ParseMode.HTML,
            reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton("🛑 Stop", callback_data=f"cg_stop#{query.message.chat.id}")]]),
        )
        await _run_group_purge(client, query.message.chat.id, start_id, end_id, query.message)

    elif query.data.startswith("cg_remote#"):
        parts = query.data.split("#")
        if len(parts) != 4:
            return await query.answer()
        start_id, end_id, target_chat_id = int(parts[1]), int(parts[2]), int(parts[3])
        await query.answer("Remote cleanup started...")
        await query.message.edit_text(
            f"🧹 Cleaning group <code>{target_chat_id}</code> (<code>{start_id:,}</code> → <code>{end_id:,}</code>)...",
            parse_mode=enums.ParseMode.HTML,
            reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton("🛑 Stop", callback_data=f"cg_stop#{target_chat_id}")]]),
        )
        await _run_group_purge(client, target_chat_id, start_id, end_id, query.message, auto_delete_status=False)


# Run in group=1 so group=0 handlers (new_chat_members save_group & admin commands) are never shadowed
@Client.on_message(filters.group & filters.incoming & ~filters.service & ~filters.command(_BYPASS_COMMANDS), group=1)
async def give_filter(client, message):
    if not message.from_user:
        return
    user_id = message.from_user.id
    chat_id = message.chat.id

    if is_maintenance_active(user_id):
        return

    asyncio.create_task(db.track_user_activity(user_id, message.from_user.first_name or "User"))

    is_user_admin = await is_admin(client, chat_id, user_id)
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

    search = normalize_search_query(text_lower)
    if not search:
        return

    await auto_filter(client, message, search=search, is_user_admin=is_user_admin)


async def auto_filter(client, msg, spoll=False, search=None, is_user_admin: bool = False):
    if not spoll:
        message = msg
        query_text = search or message.text.strip().lower()
        files, offset, total_results = await get_search_results(query_text, offset=0, filter=True)
        if not files:
            if get_bot_setting('SPELL_CHECK_REPLY', True):
                return await advantage_spell_chok(msg, is_user_admin=is_user_admin)
            return
    else:
        message = msg.message.reply_to_message
        query_text, files, offset, total_results = spoll
        if message and message.from_user:
            is_user_admin = await is_admin(client, message.chat.id, message.from_user.id)

    pre = 'filep' if get_bot_setting('PROTECT_CONTENT', False) else 'file'
    btn = generate_file_buttons(files, pre, bool(get_bot_setting('SINGLE_BUTTON', True)))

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
        if get_bot_setting('AUTO_DELETE', False):
            asyncio.create_task(safe_delete(status_msg, _gm_delay()))
    else:
        status_msg = await msg.message.edit_text(
            cap,
            parse_mode=enums.ParseMode.HTML,
            reply_markup=InlineKeyboardMarkup(btn),
        )
        if get_bot_setting('AUTO_DELETE', False):
            asyncio.create_task(safe_delete(status_msg, _gm_delay()))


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

    pre = 'filep' if get_bot_setting('PROTECT_CONTENT', False) else 'file'
    btn = generate_file_buttons(files, pre, bool(get_bot_setting('SINGLE_BUTTON', True)))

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


@Client.on_callback_query(
    filters.regex(r"^(file|filep|checksub|checksubp)#|^(close_data|pages|start|help|about|user_verify_status|admin_stats|admin_settings|admin_cmds|admin_dbclean|hin|mar|tel)$"),
    group=1,
)
async def cb_handler(client: Client, query: CallbackQuery):
    if query.data == "close_data":
        await safe_delete(query.message)
        return

    if query.data == "pages":
        await query.answer()
        return

    if is_maintenance_active(query.from_user.id if query.from_user else None):
        return await query.answer("🛠️ Bot is currently under maintenance.", show_alert=True)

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
                return await query.answer("This is not your movie choice. Submit your own request!", show_alert=True)

        await deliver_file(client, query, file_id, ident)

    elif query.data in LANGUAGE_ALERTS:
        await query.answer(LANGUAGE_ALERTS[query.data], show_alert=True)

    elif query.data == "start":
        text, reply_markup = build_home_screen(query.from_user)
        try:
            await query.message.edit_text(
                text=text,
                reply_markup=reply_markup,
                parse_mode=enums.ParseMode.HTML,
            )
        except MessageNotModified:
            pass
        await query.answer()

    elif query.data in ("help", "about"):
        text_map = {
            "help": script.HELP_TXT.format(query.from_user.mention, temp.U_NAME),
            "about": script.ABOUT_TXT.format(temp.B_NAME, BOT_VERSION),
        }
        buttons = [[InlineKeyboardButton('🏠 Home', callback_data='start'), InlineKeyboardButton('🔐 Close', callback_data='close_data')]]
        try:
            await query.message.edit_text(
                text=text_map[query.data],
                reply_markup=InlineKeyboardMarkup(buttons),
                parse_mode=enums.ParseMode.HTML,
            )
        except MessageNotModified:
            pass
        await query.answer()

    elif query.data == "user_verify_status":
        verify_status = await get_verify_status(query.from_user.id)
        expire_date = verify_status.get("date", "N/A")
        expire_time = verify_status.get("time", "N/A")
        if not get_bot_setting('IS_VERIFY', IS_VERIFY):
            text = "<b>🔐 Verification:</b> Currently <code>OFF</code> (free access)."
        elif await check_verification(client, query.from_user):
            text = f"<b>🔐 Status: Verified ☑</b>\n\n• <b>Expire Date:</b> <code>{expire_date}</code>\n• <b>Expire Time:</b> <code>{expire_time}</code>"
        else:
            text = f"<b>🔐 Status: Not Verified ❌</b>\n\n• <b>Expired on:</b> <code>{expire_date} {expire_time}</code>"
        buttons = [[InlineKeyboardButton('🏠 Home', callback_data='start'), InlineKeyboardButton('🔐 Close', callback_data='close_data')]]
        try:
            await query.message.edit_text(text=text, reply_markup=InlineKeyboardMarkup(buttons), parse_mode=enums.ParseMode.HTML)
        except MessageNotModified:
            pass
        await query.answer()

    elif query.data in ("admin_stats", "admin_settings", "admin_cmds", "admin_dbclean"):
        if query.from_user.id not in ADMINS:
            return await query.answer("Admins only!", show_alert=True)

        back_btns = [[InlineKeyboardButton('🏠 Admin Home', callback_data='start'), InlineKeyboardButton('🔐 Close', callback_data='close_data')]]
        if query.data == "admin_settings":
            text = build_admin_settings_text()
            markup = build_admin_settings_markup()
        elif query.data == "admin_cmds":
            text = script.ADMIN_CMDS_TXT.format(version=BOT_VERSION)
            markup = InlineKeyboardMarkup(back_btns)
        elif query.data == "admin_dbclean":
            await query.answer("Scanning database...")
            text, markup = await _build_report()
        else:
            await query.answer("Fetching stats...")
            text = await build_live_stats_text(force_refresh=True)
            markup = InlineKeyboardMarkup([
                [InlineKeyboardButton('🔄 Refresh', callback_data='admin_stats'), InlineKeyboardButton('🏠 Admin Home', callback_data='start')],
                [InlineKeyboardButton('🔐 Close', callback_data='close_data')],
            ])

        try:
            await query.message.edit_text(
                text=text,
                reply_markup=markup,
                parse_mode=enums.ParseMode.HTML,
            )
        except MessageNotModified:
            pass
        if query.data in ("admin_settings", "admin_cmds"):
            await query.answer()


async def advantage_spell_chok(msg, is_user_admin: bool = False):
    movielist = await get_spell_suggestions(msg.text)
    if not movielist:
        try:
            err = await msg.reply("No records matching spelling permutations found.")
            if get_bot_setting('AUTO_DELETE', False):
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
        if get_bot_setting('AUTO_DELETE', False):
            asyncio.create_task(safe_delete(spell_msg, _gm_delay()))
            if not is_user_admin and get_bot_setting('GROUP_AUTO_CLEAN', True):
                asyncio.create_task(safe_delete(msg, _gm_delay()))
    except SlowmodeWait:
        pass
