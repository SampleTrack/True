"""Media delivery and channel message iteration helpers."""

from __future__ import annotations

import asyncio
import logging
from typing import Any

from pyrogram.errors import FloodWait
from pyrogram.types import Message

from app.db.media import FileDoc, refresh_file_id

logger = logging.getLogger(__name__)


def get_file_id(msg: Message) -> Any | None:
    if not msg.media:
        return None
    for message_type in (
        "photo",
        "animation",
        "audio",
        "document",
        "video",
        "video_note",
        "voice",
        "sticker",
    ):
        obj = getattr(msg, message_type, None)
        if obj:
            obj.message_type = message_type
            return obj
    return None


async def iter_channel_messages(client: Any, chat_id: int, first_id: int, last_id: int):
    """Version-safe replacement for client.iter_messages()."""
    start_id, end_id = min(first_id, last_id), max(first_id, last_id)
    for batch_start in range(start_id, end_id + 1, 200):
        ids = list(range(batch_start, min(batch_start + 200, end_id + 1)))
        try:
            messages = await client.get_messages(chat_id, ids)
        except FloodWait as error:
            await asyncio.sleep(error.value)
            messages = await client.get_messages(chat_id, ids)
        except Exception:
            logger.exception("get_messages failed for %s %s", chat_id, ids[:1])
            continue
        for message in messages or []:
            if message and not getattr(message, "empty", False):
                yield message


async def send_file_to_user(
    client: Any,
    user_id: int,
    file: FileDoc,
    *,
    protect: bool,
    caption: str,
) -> Any:
    """Direct delivery with automatic stale file-reference recovery."""
    try:
        return await client.send_cached_media(
            chat_id=user_id,
            file_id=file.file_id,
            caption=caption,
            protect_content=protect,
        )
    except Exception as error:
        text = str(error).upper()
        recoverable = (
            "FILE_REFERENCE" in text or "FILE_ID_INVALID" in text or "MEDIA_EMPTY" in text
        )
        if not recoverable or not file.source_chat_id or not file.source_message_id:
            raise
        source = await client.get_messages(file.source_chat_id, file.source_message_id)
        media = getattr(source, source.media.value, None) if source and source.media else None
        if not media:
            raise
        await refresh_file_id(file.file_unique_id, media.file_id)
        return await client.send_cached_media(
            chat_id=user_id,
            file_id=media.file_id,
            caption=caption,
            protect_content=protect,
        )


async def deliver_file(
    client: Any,
    *,
    user_id: int,
    mention: str,
    chat_title: str,
    file: FileDoc,
    protect: bool,
) -> tuple[Any, bool]:
    """Send file to FILE_CHANNEL if configured, otherwise to user's private chat.

    Returns (sent_message, sent_to_channel).
    """
    from app.config import get_settings
    from app.services.deletion import schedule_delete
    from app.services.formatting import default_caption, esc, get_size
    from app.texts import Templates

    cfg = get_settings()
    if cfg.file_channel:
        channel_caption = Templates.CHANNEL_CAP.format(
            file_name=esc(file.file_name),
            file_size=esc(get_size(file.file_size)),
            mention=mention,
            chat_title=esc(chat_title),
        )[:1024]
        sent = await send_file_to_user(
            client,
            cfg.file_channel,
            file,
            protect=protect,
            caption=channel_caption,
        )
        if cfg.delete_delay:
            await schedule_delete(sent, cfg.delete_delay)
        return sent, True

    sent = await send_file_to_user(
        client,
        user_id,
        file,
        protect=protect,
        caption=default_caption(file),
    )
    if cfg.delete_delay:
        await schedule_delete(sent, cfg.delete_delay)
    return sent, False
