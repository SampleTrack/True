import asyncio
import html
import logging
import os
import re
import shutil
import tempfile
from typing import Optional

from pyrogram import Client, enums, filters
from pyrogram.errors import FloodWait
from pyrogram.types import Message
from yt_dlp import YoutubeDL

from info import UPDATE_CHANNEL
from utils import get_http_session, is_maintenance_active, temp

logger = logging.getLogger(__name__)

MAX_DURATION_SEC = 3600  # 60 minutes cap to protect Render RAM/disk
MAX_FILESIZE_BYTES = 200 * 1024 * 1024  # 200 MB cap
_YT_URL_RE = re.compile(r"^https?://(?:www\.|m\.|music\.)?(?:youtube\.com|youtu\.be)/", re.IGNORECASE)
_SAFE_FILENAME_RE = re.compile(r'[\\/:*?"<>|\r\n]+')
_ACTIVE_DOWNLOADS = set()


def _get_query_text(message: Message) -> str:
    if not message.text or len(message.text.split(None, 1)) < 2:
        return ""
    return message.text.split(None, 1)[1].strip()


def _clean_title(title: Optional[str], default: str = "Media") -> str:
    cleaned = _SAFE_FILENAME_RE.sub(" ", str(title or default)).strip()
    return cleaned[:60] or default


def _build_target(query: str) -> str:
    if _YT_URL_RE.match(query):
        return query
    return f"ytsearch1:{query}"


def _download_with_ytdlp(query: str, tmpdir: str, is_video: bool) -> dict:
    """Blocking yt-dlp helper executed inside asyncio.to_thread."""
    has_ffmpeg = shutil.which("ffmpeg") is not None
    outtmpl = os.path.join(tmpdir, "%(id)s.%(ext)s")

    if is_video:
        fmt = "best[ext=mp4][filesize<=200M]/best[ext=mp4]/best[filesize<=200M]/best"
        opts = {
            "format": fmt,
            "outtmpl": outtmpl,
            "noplaylist": True,
            "quiet": True,
            "no_warnings": True,
            "geo_bypass": True,
            "max_filesize": MAX_FILESIZE_BYTES,
        }
        if has_ffmpeg:
            opts["postprocessors"] = [{"key": "FFmpegVideoConvertor", "preferedformat": "mp4"}]
    else:
        fmt = "bestaudio[ext=m4a][filesize<=200M]/bestaudio[ext=m4a]/bestaudio[filesize<=200M]/bestaudio"
        opts = {
            "format": fmt,
            "outtmpl": outtmpl,
            "noplaylist": True,
            "quiet": True,
            "no_warnings": True,
            "geo_bypass": True,
            "max_filesize": MAX_FILESIZE_BYTES,
        }

    target = _build_target(query)
    with YoutubeDL(opts) as ydl:
        info = ydl.extract_info(target, download=False)
        if not info:
            raise ValueError("No matching YouTube results found.")
        entry = info["entries"][0] if "entries" in info and info["entries"] else info
        if not entry:
            raise ValueError("No matching YouTube results found.")

        if entry.get("is_live"):
            raise ValueError("Live streams are not supported.")

        duration = int(entry.get("duration") or 0)
        if duration > MAX_DURATION_SEC:
            raise ValueError(f"Media is too long ({duration // 60} min). Max allowed is {MAX_DURATION_SEC // 60} min.")

        est_size = entry.get("filesize") or entry.get("filesize_approx") or 0
        if est_size and est_size > MAX_FILESIZE_BYTES:
            raise ValueError(f"File exceeds the {MAX_FILESIZE_BYTES // (1024 * 1024)} MB safety limit.")

        result = ydl.extract_info(entry.get("webpage_url") or target, download=True)
        final_entry = result["entries"][0] if "entries" in result and result["entries"] else result
        file_path = ydl.prepare_filename(final_entry)

        if not os.path.exists(file_path):
            vid_id = str(final_entry.get("id") or "")
            for fname in os.listdir(tmpdir):
                if vid_id and fname.startswith(vid_id) and not fname.endswith((".part", ".ytdl", ".temp")):
                    file_path = os.path.join(tmpdir, fname)
                    break

        if not os.path.exists(file_path):
            raise FileNotFoundError("Downloaded file was not found on disk.")

        return {
            "file_path": file_path,
            "title": str(final_entry.get("title") or "Untitled"),
            "duration": int(final_entry.get("duration") or duration or 0),
            "uploader": str(final_entry.get("uploader") or final_entry.get("channel") or temp.B_NAME or "YouTube"),
            "webpage_url": str(final_entry.get("webpage_url") or ""),
            "thumbnail": final_entry.get("thumbnail") or (f"https://img.youtube.com/vi/{final_entry['id']}/hqdefault.jpg" if final_entry.get("id") else None),
        }


async def _fetch_thumbnail(thumb_url: Optional[str], tmpdir: str) -> Optional[str]:
    if not thumb_url:
        return None
    thumb_path = os.path.join(tmpdir, "thumb.jpg")
    try:
        session = await get_http_session()
        async with session.get(thumb_url) as resp:
            if resp.status == 200:
                content = await resp.read()
                if content:
                    with open(thumb_path, "wb") as f:
                        f.write(content)
                    return thumb_path
    except Exception as e:
        logger.debug(f"Thumbnail download skipped: {e}")
    return None


@Client.on_message(filters.command(["song", "mp3"]) & filters.private & filters.incoming)
async def song_handler(client: Client, message: Message):
    if not message.from_user:
        return
    uid = message.from_user.id
    if uid in temp.BANNED_USERS or is_maintenance_active(uid):
        return

    query = _get_query_text(message)
    if not query:
        return await message.reply_text(
            "Usage: <code>/song song name</code> or <code>/mp3 YouTube link</code>",
            parse_mode=enums.ParseMode.HTML,
        )

    if uid in _ACTIVE_DOWNLOADS:
        return await message.reply_text("⏳ Please wait for your current download to finish.")

    _ACTIVE_DOWNLOADS.add(uid)
    status_msg = await message.reply_text(
        f"🔎 <b>Searching audio for:</b> <code>{html.escape(query)}</code>",
        parse_mode=enums.ParseMode.HTML,
    )
    try:
        with tempfile.TemporaryDirectory() as tmpdir:
            await status_msg.edit_text("⬇️ <b>Downloading audio...</b>", parse_mode=enums.ParseMode.HTML)
            data = await asyncio.to_thread(_download_with_ytdlp, query, tmpdir, False)
            thumb_path = await _fetch_thumbnail(data["thumbnail"], tmpdir)

            safe_title = _clean_title(data["title"], "Audio")
            ext = os.path.splitext(data["file_path"])[1] or ".m4a"
            bot_tag = f"@{temp.U_NAME}" if temp.U_NAME else "Bot"
            escaped_song_title = html.escape(data["title"][:120])
            cap = (
                f"🎵 <b>{escaped_song_title}</b>\n"
                f"📢 <a href='{UPDATE_CHANNEL}'>Updates</a> | {html.escape(bot_tag)}"
            )
            try:
                await message.reply_audio(
                    audio=data["file_path"],
                    caption=cap,
                    parse_mode=enums.ParseMode.HTML,
                    quote=False,
                    title=safe_title,
                    duration=data["duration"],
                    performer=data["uploader"][:60],
                    file_name=f"{safe_title}{ext}",
                    thumb=thumb_path,
                )
            except FloodWait as e:
                await asyncio.sleep(e.value)
                await message.reply_audio(
                    audio=data["file_path"],
                    caption=cap,
                    parse_mode=enums.ParseMode.HTML,
                    quote=False,
                    title=safe_title,
                    duration=data["duration"],
                    performer=data["uploader"][:60],
                    file_name=f"{safe_title}{ext}",
                    thumb=thumb_path,
                )
        await status_msg.delete()
    except ValueError as e:
        await status_msg.edit_text(f"❌ <b>{html.escape(str(e))}</b>", parse_mode=enums.ParseMode.HTML)
    except Exception as e:
        logger.warning(f"/song failed for {query!r}: {e}")
        await status_msg.edit_text(
            "🚫 <b>Could not download this song. Check spelling or try a different link.</b>",
            parse_mode=enums.ParseMode.HTML,
        )
    finally:
        _ACTIVE_DOWNLOADS.discard(uid)


@Client.on_message(filters.command(["video", "mp4"]) & filters.incoming)
async def video_handler(client: Client, message: Message):
    uid = message.from_user.id if message.from_user else 0
    if uid in temp.BANNED_USERS or is_maintenance_active(uid):
        return

    query = _get_query_text(message)
    if not query:
        return await message.reply_text(
            "Usage: <code>/video video name</code> or <code>/mp4 YouTube link</code>",
            parse_mode=enums.ParseMode.HTML,
        )

    if uid and uid in _ACTIVE_DOWNLOADS:
        return await message.reply_text("⏳ Please wait for your current download to finish.")

    if uid:
        _ACTIVE_DOWNLOADS.add(uid)
    status_msg = await message.reply_text(
        f"🔎 <b>Finding video:</b> <code>{html.escape(query)}</code>",
        parse_mode=enums.ParseMode.HTML,
    )
    requester = message.from_user.mention if message.from_user else html.escape(message.chat.title or "Admin")
    try:
        with tempfile.TemporaryDirectory() as tmpdir:
            await status_msg.edit_text("⬇️ <b>Downloading video...</b>", parse_mode=enums.ParseMode.HTML)
            data = await asyncio.to_thread(_download_with_ytdlp, query, tmpdir, True)
            thumb_path = await _fetch_thumbnail(data["thumbnail"], tmpdir)

            safe_title = _clean_title(data["title"], "Video")
            ext = os.path.splitext(data["file_path"])[1] or ".mp4"
            escaped_title = html.escape(data["title"][:120])
            webpage_url = data["webpage_url"]
            title_link = (
                f"<a href='{html.escape(webpage_url, quote=True)}'>{escaped_title}</a>"
                if webpage_url
                else escaped_title
            )
            cap = f"🎬 <b>Title:</b> {title_link}\n👤 <b>Requested by:</b> {requester}"
            try:
                await client.send_video(
                    chat_id=message.chat.id,
                    video=data["file_path"],
                    duration=data["duration"],
                    file_name=f"{safe_title}{ext}",
                    thumb=thumb_path,
                    caption=cap,
                    parse_mode=enums.ParseMode.HTML,
                    supports_streaming=True,
                    reply_to_message_id=message.id,
                )
            except FloodWait as e:
                await asyncio.sleep(e.value)
                await client.send_video(
                    chat_id=message.chat.id,
                    video=data["file_path"],
                    duration=data["duration"],
                    file_name=f"{safe_title}{ext}",
                    thumb=thumb_path,
                    caption=cap,
                    parse_mode=enums.ParseMode.HTML,
                    supports_streaming=True,
                    reply_to_message_id=message.id,
                )
        await status_msg.delete()
    except ValueError as e:
        await status_msg.edit_text(f"❌ <b>{html.escape(str(e))}</b>", parse_mode=enums.ParseMode.HTML)
    except Exception as e:
        logger.warning(f"/video failed for {query!r}: {e}")
        await status_msg.edit_text(
            "🚫 <b>Download failed. Check spelling or try again later.</b>",
            parse_mode=enums.ParseMode.HTML,
        )
    finally:
        if uid:
            _ACTIVE_DOWNLOADS.discard(uid)
