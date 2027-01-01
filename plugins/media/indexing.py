import asyncio
import html
import logging
import re
import uuid

from pyrogram import Client, enums, filters
from pyrogram.errors import FloodWait
from pyrogram.types import InlineKeyboardButton, InlineKeyboardMarkup

from database.ia_filterdb import is_allowed_video_media, save_file, unpack_new_file_id
from info import ADMINS, CHANNELS, LOG_CHANNEL
from plugins.admin.automation import queue_new_file_notify
from plugins.admin.noaudio import check_file_has_audio
from utils import TTLCache, is_maintenance_active, safe_delete, temp

logger = logging.getLogger(__name__)

media_filter = filters.document | filters.video | filters.audio
_INDEX_LOCK = asyncio.Lock()
_INDEX_CANCEL = False
PENDING_SUBMISSIONS = TTLCache(maxsize=500, ttl=86400)

_TG_POST_LINK_RE = re.compile(
    r"https?://(?:t\.me|telegram\.me|telegram\.dog)/(?:(c)/(\d+)|([a-zA-Z0-9_]{4,}))/(\d+)",
    re.IGNORECASE,
)

_RESULT_LABELS = {
    "saved": "✅ Saved to database!",
    "duplicate": "ℹ️ Already in database (duplicate).",
    "rejected_non_video": "❌ Rejected: Non-media files (zip, pdf, images, text, etc.) are not allowed.",
    "rejected_no_audio": "❌ Rejected: Video has no audio track.",
    "unsupported": "❌ Unsupported message (no media found).",
    "error": "❌ Failed to save media.",
}


def parse_channel_post_link(text: str):
    """Extract (chat_id_or_username, message_id, matched_url) from a Telegram post link."""
    if not text:
        return None
    m = _TG_POST_LINK_RE.search(text)
    if not m:
        return None
    is_private, priv_id, username, msg_id_str = m.groups()
    if is_private and priv_id:
        chat_id = int(f"-100{priv_id}")
    elif username:
        chat_id = username
    else:
        return None
    return chat_id, int(msg_id_str), m.group(0)


async def _validate_and_save_media(bot, message):
    """Extract media from message, enforce all video/audio/metadata criteria, and save to DB."""
    for file_type in ("document", "video", "audio"):
        media = getattr(message, file_type, None)
        if media is not None:
            break
    else:
        return "unsupported"

    media.file_type = file_type
    media.caption = message.caption

    raw_name = getattr(media, "file_name", None) or (message.caption[:100] if message.caption else None) or ""
    clean_name = " ".join(re.sub(r"(_|\-|\.|\+)", " ", str(raw_name)).split())
    file_size = getattr(media, "file_size", 0)
    mime_type = getattr(media, "mime_type", None)

    if not is_allowed_video_media(clean_name, file_size, file_type, mime_type):
        return "rejected_non_video"

    is_video_stream = file_type == "video" or (mime_type or "").lower().startswith("video/")
    if is_video_stream:
        has_audio = await check_file_has_audio(bot, media.file_id, raw_name)
        if has_audio is False:
            logger.info(f"Skipped no-audio video during indexing: {raw_name!r}")
            return "rejected_no_audio"

    saved, code = await save_file(media, skip_criteria=True)
    if saved:
        file_id = unpack_new_file_id(media.file_id)
        file_name = clean_name or "New File"
        queue_new_file_notify(file_name, file_size, file_id)
        return "saved"
    return "duplicate" if code == 0 else "error"


async def _run_batch_index(bot, status_msg, chat_id, start_id: int, last_msg_id: int):
    global _INDEX_CANCEL
    counts = {
        "total": 0,
        "saved": 0,
        "duplicate": 0,
        "rejected_non_video": 0,
        "rejected_no_audio": 0,
        "unsupported": 0,
        "error": 0,
    }
    async with _INDEX_LOCK:
        _INDEX_CANCEL = False
        try:
            async for msg in bot.iter_messages(chat_id, last_msg_id, start_id):
                if _INDEX_CANCEL:
                    break
                counts["total"] += 1
                if msg.empty or not (msg.document or msg.video or msg.audio):
                    counts["unsupported"] += 1
                else:
                    try:
                        res = await _validate_and_save_media(bot, msg)
                        counts[res] = counts.get(res, 0) + 1
                    except FloodWait as e:
                        await asyncio.sleep(e.value)
                    except Exception:
                        counts["error"] += 1

                if counts["total"] % 50 == 0:
                    try:
                        await status_msg.edit_text(
                            f"📥 <b>Indexing in Progress...</b>\n"
                            f"• Scanned: <code>{counts['total']:,}</code> / <code>{last_msg_id - start_id + 1:,}</code>\n"
                            f"• Saved: <code>{counts['saved']:,}</code> | Dup: <code>{counts['duplicate']:,}</code>\n"
                            f"• Rejected (Non-Media): <code>{counts['rejected_non_video']:,}</code> | No-Audio: <code>{counts['rejected_no_audio']:,}</code>",
                            parse_mode=enums.ParseMode.HTML,
                            reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton("🛑 Cancel", callback_data="index_cancel")]]),
                        )
                    except Exception:
                        pass
                await asyncio.sleep(0.05)

            header = "🛑 <b>Indexing Cancelled</b>" if _INDEX_CANCEL else "✅ <b>Indexing Completed</b>"
            await status_msg.edit_text(
                f"{header}\n\n"
                f"• Total Scanned: <code>{counts['total']:,}</code>\n"
                f"• Saved: <code>{counts['saved']:,}</code>\n"
                f"• Duplicates Skipped: <code>{counts['duplicate']:,}</code>\n"
                f"• Rejected (Non-Media / Corrupt): <code>{counts['rejected_non_video']:,}</code>\n"
                f"• Rejected (No Audio): <code>{counts['rejected_no_audio']:,}</code>\n"
                f"• Empty / Non-Media: <code>{counts['unsupported']:,}</code> | Errors: <code>{counts['error']:,}</code>",
                parse_mode=enums.ParseMode.HTML,
            )
        except Exception as e:
            await status_msg.edit_text(f"❌ Indexing failed: <code>{html.escape(str(e))}</code>", parse_mode=enums.ParseMode.HTML)
        finally:
            _INDEX_CANCEL = False


@Client.on_message(filters.chat(CHANNELS) & media_filter)
async def media(bot, message):
    """Auto-index live media posts from configured CHANNELS."""
    await _validate_and_save_media(bot, message)


@Client.on_edited_message(filters.chat(CHANNELS) & media_filter)
async def edited_media(bot, message):
    """Re-check edited channel posts in case a missing caption/name was added."""
    await _validate_and_save_media(bot, message)


@Client.on_message(filters.private & media_filter & filters.incoming, group=-1)
async def pm_media_submission(bot, message):
    """Ask admin to index, or send non-admin PM media to LOG_CHANNEL for admin approval."""
    if not message.from_user:
        return
    uid = message.from_user.id
    if uid in temp.BANNED_USERS or is_maintenance_active(uid):
        return

    sub_id = uuid.uuid4().hex[:8]
    PENDING_SUBMISSIONS[sub_id] = {
        "user_id": uid,
        "user_mention": message.from_user.mention,
        "kind": "media",
        "chat_id": message.chat.id,
        "message_id": message.id,
    }

    if uid in ADMINS:
        btn = InlineKeyboardMarkup([
            [InlineKeyboardButton("📥 Index This File", callback_data=f"sub#idx#{sub_id}")],
            [InlineKeyboardButton("❌ Cancel", callback_data=f"sub#cancel#{sub_id}")],
        ])
        await message.reply_text(
            "<b>📥 Index Shared File?</b>\n"
            "<i>Will verify valid media (document/video/audio), audio track, and duplicates before saving.</i>",
            parse_mode=enums.ParseMode.HTML,
            reply_markup=btn,
            quote=True,
        )
        return

    target_log = LOG_CHANNEL or (ADMINS[0] if ADMINS else None)
    if not target_log:
        return await message.reply_text("❌ Submission system is not configured yet.")

    await message.reply_text(
        "📩 <b>Your file has been sent to admins for review.</b>\n"
        "You will be notified here once it is approved or rejected.",
        parse_mode=enums.ParseMode.HTML,
        quote=True,
    )
    try:
        copied = await message.copy(target_log)
        btn = InlineKeyboardMarkup([
            [
                InlineKeyboardButton("✅ Approve & Index", callback_data=f"sub#approve#{sub_id}"),
                InlineKeyboardButton("❌ Reject", callback_data=f"sub#reject#{sub_id}"),
            ]
        ])
        await bot.send_message(
            chat_id=target_log,
            text=(
                "📥 <b>New User File Submission</b>\n\n"
                f"• <b>From:</b> {message.from_user.mention} (<code>{uid}</code>)\n"
                "• <b>Action:</b> Approve to validate &amp; index, or Reject."
            ),
            parse_mode=enums.ParseMode.HTML,
            reply_to_message_id=copied.id,
            reply_markup=btn,
        )
    except Exception as e:
        logger.warning(f"Failed forwarding user file submission to log channel: {e}")


@Client.on_message(
    filters.private & filters.text & filters.incoming & ~filters.regex(r"^/") & filters.regex(_TG_POST_LINK_RE),
    group=-1,
)
async def pm_link_submission(bot, message):
    """Ask admin to index a pasted channel post link, or send non-admin links for admin approval."""
    if not message.from_user:
        return
    uid = message.from_user.id
    if uid in temp.BANNED_USERS or is_maintenance_active(uid):
        return

    parsed = parse_channel_post_link(message.text)
    if not parsed:
        return
    target_chat, target_msg_id, matched_url = parsed

    sub_id = uuid.uuid4().hex[:8]
    PENDING_SUBMISSIONS[sub_id] = {
        "user_id": uid,
        "user_mention": message.from_user.mention,
        "kind": "link",
        "target_chat": target_chat,
        "target_msg_id": target_msg_id,
        "link": matched_url,
    }

    if uid in ADMINS:
        btn = InlineKeyboardMarkup([
            [InlineKeyboardButton("📥 Index This Post", callback_data=f"sub#link1#{sub_id}")],
            [InlineKeyboardButton(f"📚 Index 1 → {target_msg_id:,}", callback_data=f"sub#linkall#{sub_id}")],
            [InlineKeyboardButton("❌ Cancel", callback_data=f"sub#cancel#{sub_id}")],
        ])
        await message.reply_text(
            f"<b>🔗 Channel Link Detected</b>\n<code>{html.escape(matched_url)}</code>\n\nChoose an action:",
            parse_mode=enums.ParseMode.HTML,
            reply_markup=btn,
            disable_web_page_preview=True,
            quote=True,
        )
        return

    target_log = LOG_CHANNEL or (ADMINS[0] if ADMINS else None)
    if not target_log:
        return await message.reply_text("❌ Submission system is not configured yet.")

    await message.reply_text(
        "📩 <b>Your channel link has been sent to admins for review.</b>\n"
        "You will be notified here once it is approved or rejected.",
        parse_mode=enums.ParseMode.HTML,
        quote=True,
    )
    try:
        btn = InlineKeyboardMarkup([
            [
                InlineKeyboardButton("✅ Approve & Index Post", callback_data=f"sub#approve#{sub_id}"),
                InlineKeyboardButton("❌ Reject", callback_data=f"sub#reject#{sub_id}"),
            ]
        ])
        await bot.send_message(
            chat_id=target_log,
            text=(
                "🔗 <b>New User Channel Link Submission</b>\n\n"
                f"• <b>From:</b> {message.from_user.mention} (<code>{uid}</code>)\n"
                f"• <b>Link:</b> <code>{html.escape(matched_url)}</code>"
            ),
            parse_mode=enums.ParseMode.HTML,
            reply_markup=btn,
            disable_web_page_preview=True,
        )
    except Exception as e:
        logger.warning(f"Failed sending user link submission to log channel: {e}")


@Client.on_callback_query(filters.regex(r"^sub#") & filters.user(ADMINS))
async def submission_callback(bot, query):
    parts = query.data.split("#", 2)
    if len(parts) != 3:
        return await query.answer()
    _, action, sub_id = parts

    if action == "cancel":
        PENDING_SUBMISSIONS.pop(sub_id, None)
        await safe_delete(query.message)
        return await query.answer("Cancelled.")

    sub = PENDING_SUBMISSIONS.pop(sub_id, None)
    if not sub:
        return await query.answer("This request has expired.", show_alert=True)

    admin_name = query.from_user.mention if query.from_user else "Admin"

    if action == "reject":
        await query.message.edit_text(
            f"❌ <b>Rejected</b> by {admin_name}\n• <b>User:</b> {sub['user_mention']}",
            parse_mode=enums.ParseMode.HTML,
        )
        try:
            await bot.send_message(
                chat_id=sub["user_id"],
                text="❌ <b>Your submitted file/link was rejected by an admin.</b>",
                parse_mode=enums.ParseMode.HTML,
            )
        except Exception:
            pass
        return await query.answer("Rejected & user notified.")

    if action == "idx":
        await query.answer("Checking & indexing...")
        orig = await bot.get_messages(sub["chat_id"], sub["message_id"])
        res = await _validate_and_save_media(bot, orig) if orig else "unsupported"
        return await query.message.edit_text(_RESULT_LABELS.get(res, res), parse_mode=enums.ParseMode.HTML)

    if action == "link1":
        await query.answer("Fetching & indexing post...")
        try:
            orig = await bot.get_messages(sub["target_chat"], sub["target_msg_id"])
            res = await _validate_and_save_media(bot, orig) if orig else "unsupported"
            await query.message.edit_text(_RESULT_LABELS.get(res, res), parse_mode=enums.ParseMode.HTML)
        except Exception as e:
            await query.message.edit_text(f"❌ Could not access post: <code>{html.escape(str(e))}</code>", parse_mode=enums.ParseMode.HTML)
        return

    if action == "linkall":
        if _INDEX_LOCK.locked():
            return await query.answer("Another indexing job is already running!", show_alert=True)
        await query.answer("Starting batch index...")
        await query.message.edit_text(
            f"📥 <b>Starting Indexing</b> (<code>1</code> → <code>{sub['target_msg_id']:,}</code>)...",
            parse_mode=enums.ParseMode.HTML,
            reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton("🛑 Cancel", callback_data="index_cancel")]]),
        )
        await _run_batch_index(bot, query.message, sub["target_chat"], 1, sub["target_msg_id"])
        return

    if action == "approve":
        await query.answer("Processing approval...")
        try:
            if sub["kind"] == "media":
                orig = await bot.get_messages(sub["chat_id"], sub["message_id"])
            else:
                orig = await bot.get_messages(sub["target_chat"], sub["target_msg_id"])
            res = await _validate_and_save_media(bot, orig) if orig else "unsupported"
        except Exception as e:
            logger.warning(f"Approval fetch failed: {e}")
            res = "error"

        status_label = _RESULT_LABELS.get(res, res)
        await query.message.edit_text(
            f"<b>Reviewed by {admin_name}</b>\n• <b>User:</b> {sub['user_mention']}\n• <b>Result:</b> {status_label}",
            parse_mode=enums.ParseMode.HTML,
        )

        if res == "saved":
            user_msg = "✅ <b>Approved!</b> Your submitted file/link passed all checks and was added to the database."
        elif res == "duplicate":
            user_msg = "ℹ️ <b>Approved!</b> Your submitted file/link is already in the database."
        else:
            user_msg = (
                "⚠️ <b>Submission Reviewed:</b> Admins approved your request, but it did not pass database criteria "
                f"(<code>{html.escape(status_label)}</code>)."
            )
        try:
            await bot.send_message(chat_id=sub["user_id"], text=user_msg, parse_mode=enums.ParseMode.HTML)
        except Exception:
            pass


@Client.on_callback_query(filters.regex(r"^index_cancel$") & filters.user(ADMINS))
async def index_cancel_callback(bot, query):
    global _INDEX_CANCEL
    _INDEX_CANCEL = True
    await query.answer("Cancelling indexing...")


@Client.on_message(filters.command("index") & filters.private & filters.user(ADMINS))
async def index_command(bot, message):
    """Manual channel indexer: reply to a forwarded channel post or pass /index <chat_id> <last_id> [start_id]."""
    if _INDEX_LOCK.locked():
        return await message.reply_text("⚠️ Indexing is already in progress. Please wait or cancel it first.")

    start_id = 1
    chat_id = None
    last_msg_id = None

    reply = message.reply_to_message
    if reply and reply.forward_from_chat:
        chat_id = reply.forward_from_chat.id
        last_msg_id = reply.forward_from_message_id
        if len(message.command) > 1 and message.command[1].isdigit():
            start_id = max(1, int(message.command[1]))
    elif len(message.command) >= 3:
        raw_chat = message.command[1]
        chat_id = int(raw_chat) if raw_chat.lstrip("-").isdigit() else raw_chat
        if message.command[2].isdigit():
            last_msg_id = int(message.command[2])
        if len(message.command) > 3 and message.command[3].isdigit():
            start_id = max(1, int(message.command[3]))
    elif len(message.command) == 2:
        parsed = parse_channel_post_link(message.command[1])
        if parsed:
            chat_id, last_msg_id, _ = parsed

    if not chat_id or not last_msg_id or last_msg_id < start_id:
        return await message.reply_text(
            "<b>📥 Manual Channel Indexer</b>\n\n"
            "• <b>Method 1:</b> Forward the last message from your channel, then reply to it with <code>/index [start_id]</code>\n"
            "• <b>Method 2:</b> <code>/index &lt;channel_link&gt;</code> (e.g. <code>https://t.me/c/123456/5000</code>)\n"
            "• <b>Method 3:</b> <code>/index &lt;chat_id&gt; &lt;last_msg_id&gt; [start_msg_id]</code>",
            parse_mode=enums.ParseMode.HTML,
        )

    status_msg = await message.reply_text(
        f"📥 <b>Starting Indexing</b>\n• Chat: <code>{html.escape(str(chat_id))}</code>\n• Range: <code>{start_id:,}</code> → <code>{last_msg_id:,}</code>",
        parse_mode=enums.ParseMode.HTML,
        reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton("🛑 Cancel", callback_data="index_cancel")]]),
    )
    await _run_batch_index(bot, status_msg, chat_id, start_id, last_msg_id)