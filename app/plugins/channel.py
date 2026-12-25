"""Automatic indexing for configured source channels."""

from __future__ import annotations

import logging

from pyrogram import Client, filters

from app.db.media import save_file
from app.plugins.filters import indexed_channel

logger = logging.getLogger(__name__)

SUPPORTED_MEDIA = filters.document | filters.video | filters.audio


async def index_message(message) -> str | None:
    for file_type in ("document", "video", "audio"):
        media = getattr(message, file_type, None)
        if media:
            break
    else:
        return None

    file_name = getattr(media, "file_name", None) or f"{file_type}_{message.id}"

    return await save_file(
        file_id=media.file_id,
        file_unique_id=media.file_unique_id,
        file_name=file_name,
        file_size=getattr(media, "file_size", 0) or 0,
        file_type=file_type,
        mime_type=getattr(media, "mime_type", None),
        caption=message.caption,
        source_chat_id=message.chat.id,
        source_message_id=message.id,
    )


@Client.on_message(indexed_channel & SUPPORTED_MEDIA)
async def automatic_index(client, message) -> None:
    try:
        await index_message(message)
    except Exception:
        logger.exception(
            "Automatic indexing failed: chat=%s message=%s",
            message.chat.id,
            message.id,
        )
