import logging

from pyrogram import Client, filters

from database.ia_filterdb import save_file
from info import CHANNELS

logger = logging.getLogger(__name__)

SUPPORTED_MEDIA = filters.document | filters.video | filters.audio


async def index_message(message) -> str | None:
    for file_type in ("document", "video", "audio"):
        media = getattr(message, file_type, None)
        if media:
            break
    else:
        return None

    file_name = (
        getattr(media, "file_name", None)
        or f"{file_type}_{message.id}"
    )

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


if CHANNELS:

    @Client.on_message(filters.chat(CHANNELS) & SUPPORTED_MEDIA)
    async def automatic_index(client, message):
        try:
            await index_message(message)
        except Exception:
            logger.exception(
                "Automatic indexing failed: chat=%s message=%s",
                message.chat.id,
                message.id,
            )