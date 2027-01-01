import asyncio
import html
import logging
import os
import struct
import tempfile
from typing import Optional

from pyrogram import Client, enums, filters
from pyrogram.errors import FloodWait
from pyrogram.types import InlineKeyboardButton, InlineKeyboardMarkup

from database.ia_filterdb import Media, invalidate_media_cache
from info import ADMINS
from utils import TTLCache, get_size, safe_delete

logger = logging.getLogger(__name__)

NO_AUDIO_RESULTS = TTLCache(maxsize=50, ttl=3600)
NO_AUDIO_STOP = set()


def _read_ebml_vint(buf: bytes, pos: int, mask_first_bit: bool = True):
    """Read an EBML variable-length integer; returns (value, next_pos) or (None, pos)."""
    if pos >= len(buf):
        return None, pos
    first = buf[pos]
    if first == 0:
        return None, pos + 1
    length = 1
    mask = 0x80
    while length <= 8 and not (first & mask):
        mask >>= 1
        length += 1
    if length > 8 or pos + length > len(buf):
        return None, pos + 1
    val = first & (mask - 1) if mask_first_bit else first
    for i in range(1, length):
        val = (val << 8) | buf[pos + i]
    return val, pos + length


def _inspect_mkv_tracks(data: bytes) -> Optional[bool]:
    """Parse MKV/WebM EBML Tracks element. Returns True=has audio, False=video-only, None=inconclusive."""
    tracks_idx = data.find(b"\x16\x54\xae\x6b")
    if tracks_idx == -1:
        return None

    pos = tracks_idx + 4
    tracks_size, pos = _read_ebml_vint(data, pos, mask_first_bit=True)
    if tracks_size is None:
        return None

    # Unknown/indefinite size or larger than buffer
    tracks_end = min(len(data), pos + tracks_size) if tracks_size < 0x00FFFFFFFFFFFFFF else len(data)
    cluster_idx = data.find(b"\x1f\x43\xb6\x75", pos)
    reached_end = (pos + tracks_size <= len(data)) or (cluster_idx != -1)
    if cluster_idx != -1 and cluster_idx < tracks_end:
        tracks_end = cluster_idx

    has_video = False
    has_audio = False

    while pos + 2 < tracks_end:
        elem_id, next_pos = _read_ebml_vint(data, pos, mask_first_bit=False)
        if elem_id is None:
            break
        elem_size, data_pos = _read_ebml_vint(data, next_pos, mask_first_bit=True)
        if elem_size is None:
            break
        if elem_id == 0xAE:  # TrackEntry
            entry_end = min(tracks_end, data_pos + elem_size)
            epos = data_pos
            while epos + 2 < entry_end:
                sub_id, s_next = _read_ebml_vint(data, epos, mask_first_bit=False)
                if sub_id is None:
                    break
                sub_size, s_data = _read_ebml_vint(data, s_next, mask_first_bit=True)
                if sub_size is None:
                    break
                if sub_id == 0x83 and sub_size == 1 and s_data < entry_end:  # TrackType
                    t_type = data[s_data]
                    if t_type == 1:
                        has_video = True
                    elif t_type == 2:
                        has_audio = True
                epos = s_data + sub_size
            pos = entry_end
        else:
            pos = data_pos + elem_size

    if has_audio:
        return True
    if has_video and reached_end:
        return False
    return None


def _inspect_mp4_moov(data: bytes) -> Optional[bool]:
    """Parse MP4/MOV moov->hdlr boxes. Returns True=has audio, False=video-only, None=moov not in prefix."""
    n = len(data)
    pos = 0
    moov_slice = None

    while pos + 8 <= n:
        size, box_type = struct.unpack(">I4s", data[pos : pos + 8])
        hdr_len = 8
        if size == 1:
            if pos + 16 > n:
                break
            size = struct.unpack(">Q", data[pos + 8 : pos + 16])[0]
            hdr_len = 16
        elif size == 0:
            size = n - pos
        if size < hdr_len:
            break
        if box_type == b"moov":
            if pos + size <= n:
                moov_slice = data[pos + hdr_len : pos + size]
            break
        pos += size

    if moov_slice is None:
        return None

    has_video = False
    has_audio = False
    idx = 0
    while True:
        idx = moov_slice.find(b"hdlr", idx)
        if idx == -1 or idx + 16 > len(moov_slice):
            break
        # ISO-BMFF hdlr: 4-byte 'hdlr', 4-byte version+flags, 4-byte pre_defined, 4-byte handler_type
        handler_type = moov_slice[idx + 12 : idx + 16]
        if handler_type == b"soun":
            has_audio = True
            break
        if handler_type == b"vide":
            has_video = True
        idx += 4

    if has_audio:
        return True
    if has_video:
        return False
    return None


def inspect_media_has_audio(data: bytes, file_name: str = "") -> Optional[bool]:
    """Inspect video container header bytes; True=has audio, False=no audio, None=inconclusive."""
    if not data or len(data) < 16:
        return None

    if data.startswith(b"\x1a\x45\xdf\xa3"):
        res = _inspect_mkv_tracks(data)
        if res is not None:
            return res

    if len(data) >= 12 and data[4:8] == b"ftyp":
        res = _inspect_mp4_moov(data)
        if res is not None:
            return res

    # Fallback to pymediainfo if libmediainfo native library is available on host
    try:
        from pymediainfo import MediaInfo
        if MediaInfo.can_parse():
            suffix = os.path.splitext(file_name or "")[1] or ".bin"
            with tempfile.NamedTemporaryFile(suffix=suffix, delete=True) as tmp:
                tmp.write(data)
                tmp.flush()
                mi = MediaInfo.parse(tmp.name)
                if mi.audio_tracks:
                    return True
                if mi.video_tracks and not mi.audio_tracks:
                    return False
    except Exception:
        pass

    return None


async def _fetch_header_bytes(client: Client, file_id: str, max_chunks: int = 3) -> bytes:
    """Stream up to max_chunks (1 MB each) from Telegram for header inspection."""
    buf = bytearray()
    for _ in range(2):
        try:
            async for chunk in client.stream_media(file_id, limit=max_chunks):
                buf.extend(chunk)
            return bytes(buf)
        except FloodWait as e:
            await asyncio.sleep(e.value)
        except Exception:
            return b""
    return bytes(buf)


def _build_noaudio_report(chat_id: int, scanned: int, skipped: int, found: list, stopped: bool = False):
    total_size = sum(item["file_size"] for item in found)
    header = "🛑 <b>No-Audio Scan Stopped</b>" if stopped else "✅ <b>No-Audio Video Scan Complete</b>"
    lines = [
        f"{header}\n",
        f"• <b>Videos Scanned:</b> <code>{scanned:,}</code>",
        f"• <b>Confirmed No-Audio:</b> <code>{len(found):,}</code> (<code>{get_size(total_size)}</code>)",
        f"• <b>Skipped / Inconclusive:</b> <code>{skipped:,}</code>",
    ]
    if found:
        lines.append("\n<b>🔇 Sample Files Without Audio:</b>")
        for idx, item in enumerate(found[:10], 1):
            lines.append(f"{idx}. <code>{html.escape(item['file_name'][:60])}</code> ({get_size(item['file_size'])})")
        if len(found) > 10:
            lines.append(f"<i>...and {len(found) - 10} more</i>")
        buttons = [
            [InlineKeyboardButton(f"🗑 Delete All Found ({len(found)})", callback_data=f"noaudio#ask#{chat_id}")],
            [
                InlineKeyboardButton("📄 Export List", callback_data=f"noaudio#export#{chat_id}"),
                InlineKeyboardButton("❌ Close", callback_data=f"noaudio#close#{chat_id}"),
            ],
        ]
    else:
        lines.append("\n<i>No silent/no-audio videos found in this batch.</i>")
        buttons = [[InlineKeyboardButton("❌ Close", callback_data=f"noaudio#close#{chat_id}")]]

    return "\n".join(lines), InlineKeyboardMarkup(buttons)


async def run_noaudio_scan(client: Client, status_msg, chat_id: int, limit: int = 50):
    NO_AUDIO_STOP.discard(chat_id)
    query = {
        '$or': [
            {'file_type': 'video'},
            {'mime_type': {'$regex': r'^video/', '$options': 'i'}},
        ]
    }
    cursor = Media.collection.find(
        query,
        {'_id': 1, 'file_name': 1, 'file_size': 1},
    ).sort('$natural', -1).limit(limit)

    found = []
    scanned = 0
    skipped = 0
    stopped = False
    stop_markup = InlineKeyboardMarkup([[InlineKeyboardButton("🛑 Stop Scan", callback_data=f"noaudio#stop#{chat_id}")]])

    async for doc in cursor:
        if chat_id in NO_AUDIO_STOP:
            NO_AUDIO_STOP.discard(chat_id)
            stopped = True
            break

        scanned += 1
        fid = doc['_id']
        fname = doc.get('file_name') or 'Untitled'
        fsize = doc.get('file_size') or 0

        header_bytes = await _fetch_header_bytes(client, fid, max_chunks=3)
        has_audio = inspect_media_has_audio(header_bytes, fname)
        if has_audio is False:
            found.append({'file_id': fid, 'file_name': fname, 'file_size': fsize})
        elif has_audio is None:
            skipped += 1

        if scanned % 10 == 0:
            try:
                await status_msg.edit_text(
                    f"🔍 <b>Scanning Videos for Missing Audio...</b>\n"
                    f"• Progress: <code>{scanned} / {limit}</code>\n"
                    f"• No-Audio Found: <code>{len(found)}</code> | Skipped: <code>{skipped}</code>",
                    parse_mode=enums.ParseMode.HTML,
                    reply_markup=stop_markup,
                )
            except Exception:
                pass
        await asyncio.sleep(0.05)

    NO_AUDIO_RESULTS[chat_id] = found
    text, markup = _build_noaudio_report(chat_id, scanned, skipped, found, stopped=stopped)
    try:
        await status_msg.edit_text(text, parse_mode=enums.ParseMode.HTML, reply_markup=markup)
    except Exception:
        pass


@Client.on_message(filters.command('noaudio') & filters.user(ADMINS))
async def noaudio_command(client, message):
    limit = 50
    if len(message.command) > 1 and message.command[1].isdigit():
        limit = max(1, min(500, int(message.command[1])))

    status_msg = await message.reply_text(
        f"🔍 <b>Starting No-Audio Video Scan</b> (latest <code>{limit}</code> videos)...",
        parse_mode=enums.ParseMode.HTML,
        reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton("🛑 Stop Scan", callback_data=f"noaudio#stop#{message.chat.id}")]]),
    )
    await run_noaudio_scan(client, status_msg, message.chat.id, limit=limit)


@Client.on_callback_query(filters.regex(r"^noaudio#") & filters.user(ADMINS))
async def noaudio_callback(client, query):
    parts = query.data.split("#", 2)
    if len(parts) != 3:
        return await query.answer()
    _, action, target = parts
    chat_id = int(target)

    if action == "close":
        await safe_delete(query.message)
        return await query.answer()

    if action == "stop":
        NO_AUDIO_STOP.add(chat_id)
        return await query.answer("Stopping scan...")

    if action == "scan50":
        scan_chat_id = chat_id or query.message.chat.id
        await query.answer("Starting 50-video scan...")
        await query.message.edit_text(
            "🔍 <b>Starting No-Audio Video Scan</b> (latest <code>50</code> videos)...",
            parse_mode=enums.ParseMode.HTML,
            reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton("🛑 Stop Scan", callback_data=f"noaudio#stop#{scan_chat_id}")]]),
        )
        await run_noaudio_scan(client, query.message, scan_chat_id, limit=50)
        return

    found = NO_AUDIO_RESULTS.get(chat_id)
    if not found:
        return await query.answer("Scan results expired or empty. Run /noaudio again.", show_alert=True)

    if action == "export":
        await query.answer("Exporting list...")
        path = f"noaudio_{chat_id}.txt"
        try:
            with open(path, "w", encoding="utf-8") as f:
                f.write(f"No-Audio Video Files ({len(found)}):\n\n")
                for idx, item in enumerate(found, 1):
                    f.write(f"{idx}. {item['file_name']} ({get_size(item['file_size'])}) [{item['file_id']}]\n")
            await query.message.reply_document(path, caption=f"No-audio video list ({len(found)} files)")
        finally:
            if os.path.exists(path):
                os.remove(path)
        return

    if action == "ask":
        confirm_markup = InlineKeyboardMarkup([
            [
                InlineKeyboardButton(f"✅ Confirm Delete ({len(found)})", callback_data=f"noaudio#confirm#{chat_id}"),
                InlineKeyboardButton("❌ Cancel", callback_data=f"noaudio#close#{chat_id}"),
            ]
        ])
        await query.message.edit_text(
            f"⚠️ <b>Confirm Deletion</b>\n\nPermanently delete <code>{len(found):,}</code> no-audio video records from MongoDB?",
            parse_mode=enums.ParseMode.HTML,
            reply_markup=confirm_markup,
        )
        return await query.answer()

    if action == "confirm":
        await query.answer("Deleting from DB...")
        ids = [item["file_id"] for item in found]
        deleted = 0
        for i in range(0, len(ids), 500):
            res = await Media.collection.delete_many({'_id': {'$in': ids[i : i + 500]}})
            deleted += res.deleted_count
        if deleted > 0:
            invalidate_media_cache()
        NO_AUDIO_RESULTS.pop(chat_id, None)
        await query.message.edit_text(
            f"✅ <b>Deleted <code>{deleted:,}</code> no-audio video record(s) from MongoDB!</b>",
            parse_mode=enums.ParseMode.HTML,
        )
