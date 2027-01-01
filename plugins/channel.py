import asyncio
import html
import logging
import re

from pyrogram import Client, enums, filters
from pyrogram.errors import FloodWait
from pyrogram.types import InlineKeyboardButton, InlineKeyboardMarkup

from database.ia_filterdb import is_allowed_video_media, save_file, unpack_new_file_id
from info import ADMINS, CHANNELS
from plugins.automation import queue_new_file_notify
from plugins.noaudio import check_file_has_audio

logger = logging.getLogger(__name__)

media_filter = filters.document | filters.video | filters.audio
_INDEX_LOCK = asyncio.Lock()
_INDEX_CANCEL = False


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

    # Check 1 MB header for missing audio before inserting into DB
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


@Client.on_message(filters.chat(CHANNELS) & media_filter)
async def media(bot, message):
    """Auto-index live media posts from configured CHANNELS."""
    await _validate_and_save_media(bot, message)


@Client.on_edited_message(filters.chat(CHANNELS) & media_filter)
async def edited_media(bot, message):
    """Re-check edited channel posts in case a missing caption/name was added."""
    await _validate_and_save_media(bot, message)


@Client.on_callback_query(filters.regex(r"^index_cancel$") & filters.user(ADMINS))
async def index_cancel_callback(bot, query):
    global _INDEX_CANCEL
    _INDEX_CANCEL = True
    await query.answer("Cancelling indexing...")


@Client.on_message(filters.command("index") & filters.private & filters.user(ADMINS))
async def index_command(bot, message):
    """Manual channel indexer: reply to a forwarded channel post or pass /index <chat_id> <last_id> [start_id]."""
    global _INDEX_CANCEL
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
    elif len(message.command) == 2 and message.command[1].startswith("https://t.me/"):
        parts = message.command[1].rstrip("/").split("/")
        if len(parts) >= 5 and parts[-1].isdigit():
            if parts[-3] == "c" and parts[-2].isdigit():
                chat_id = int(f"-100{parts[-2]}")
            else:
                chat_id = parts[-2]
            last_msg_id = int(parts[-1])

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
                            f"• Rejected (Non-Video/.mov/.webm): <code>{counts['rejected_non_video']:,}</code>\n"
                            f"• Rejected (No Audio): <code>{counts['rejected_no_audio']:,}</code>",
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
                f"• Rejected (Non-Video / .mov / .webm / Corrupt): <code>{counts['rejected_non_video']:,}</code>\n"
                f"• Rejected (No Audio): <code>{counts['rejected_no_audio']:,}</code>\n"
                f"• Empty / Non-Media: <code>{counts['unsupported']:,}</code> | Errors: <code>{counts['error']:,}</code>",
                parse_mode=enums.ParseMode.HTML,
            )
        except Exception as e:
            await status_msg.edit_text(f"❌ Indexing failed: <code>{html.escape(str(e))}</code>", parse_mode=enums.ParseMode.HTML)
        finally:
            _INDEX_CANCEL = False