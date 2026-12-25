import logging

from pyrogram import Client, filters
from pyrogram.errors import FloodWait

from database.ia_filterdb import delete_files
from info import ADMINS
from plugins.channel import index_message
from utils import iter_channel_messages

logger = logging.getLogger(__name__)


@Client.on_message(filters.command("index") & filters.user(ADMINS))
async def manual_index(client, message):
    """Usage: /index <channel_id> <first_message_id> <last_message_id>."""
    if len(message.command) != 4:
        return await message.reply_text(
            "<b>Manual indexing</b>\n\n"
            "Usage:\n"
            "<code>/index channel_id first_message_id last_message_id</code>\n\n"
            "Example:\n"
            "<code>/index -1001234567890 1 500</code>"
        )

    try:
        chat_id = int(message.command[1])
        first_id = int(message.command[2])
        last_id = int(message.command[3])
    except ValueError:
        return await message.reply_text("Channel ID and message IDs must be numeric.")

    if abs(last_id - first_id) > 20_000:
        return await message.reply_text("Index at most 20,000 messages in one command.")

    status = await message.reply_text("Indexing started…")
    scanned = 0
    saved = 0
    duplicate = 0
    failed = 0

    async for source in iter_channel_messages(
        client,
        chat_id,
        first_id,
        last_id,
    ):
        scanned += 1

        if not source.media:
            continue

        try:
            result = await index_message(source)
            if result == "saved":
                saved += 1
            elif result == "duplicate":
                duplicate += 1
            elif result:
                failed += 1
        except FloodWait as error:
            await client.sleep(error.value)
            try:
                result = await index_message(source)
                if result == "saved":
                    saved += 1
                elif result == "duplicate":
                    duplicate += 1
                elif result:
                    failed += 1
            except Exception:
                failed += 1
                logger.exception(
                    "Index retry failed for message %s",
                    source.id,
                )
        except Exception:
            failed += 1
            logger.exception(
                "Index failed for message %s",
                source.id,
            )

        if scanned % 100 == 0:
            try:
                await status.edit_text(
                    "<b>Indexing…</b>\n"
                    f"Scanned: <code>{scanned}</code>\n"
                    f"New: <code>{saved}</code>\n"
                    f"Updated/duplicate: <code>{duplicate}</code>\n"
                    f"Failed: <code>{failed}</code>"
                )
            except Exception:
                pass

    await status.edit_text(
        "<b>Index complete</b>\n"
        f"Scanned: <code>{scanned}</code>\n"
        f"New: <code>{saved}</code>\n"
        f"Updated/duplicate: <code>{duplicate}</code>\n"
        f"Failed: <code>{failed}</code>"
    )


@Client.on_message(filters.command("channel") & filters.user(ADMINS))
async def channel_help(client, message):
    await message.reply_text(
        "<b>Index a channel</b>\n\n"
        "1. Add the bot to the source channel as an admin.\n"
        "2. Find the first and last message IDs.\n"
        "3. Run:\n"
        "<code>/index channel_id first_id last_id</code>\n\n"
        "New files from IDs listed in <code>CHANNELS</code> are indexed automatically."
    )


@Client.on_message(filters.command("setskip") & filters.user(ADMINS))
async def setskip_help(client, message):
    await message.reply_text(
        "<code>/setskip</code> is no longer required.\n\n"
        "Use explicit message ranges:\n"
        "<code>/index channel_id first_id last_id</code>"
    )


@Client.on_message(filters.command("delete") & filters.user(ADMINS))
async def delete_indexed_files(client, message):
    query = message.text.split(None, 1)
    if len(query) != 2 or not query[1].strip():
        return await message.reply_text(
            "Usage: <code>/delete exact search terms</code>"
        )

    count = await delete_files(query[1].strip())
    await message.reply_text(
        f"Deleted <code>{count}</code> matching database record(s)."
    )
