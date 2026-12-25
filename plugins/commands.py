import asyncio
import base64
import json
import logging
import os
from pathlib import Path

from pyrogram import Client, filters
from pyrogram.errors import ChatAdminRequired, FloodWait
from pyrogram.types import InlineKeyboardButton, InlineKeyboardMarkup

from database.ia_filterdb import get_file_details
from database.session_db import consume_verify_token, resolve_file_ref
from info import (
    ADMINS,
    AUTH_CHANNEL,
    BATCH_FILE_CAPTION,
    BOT_VERSION,
    DELETE_DELAY,
    IS_VERIFY,
    PROTECT_CONTENT,
    SUPPORT_CHAT,
    UPDATE_CHANNEL,
    VERIFY_HOURS,
)
from Script import script
from utils import (
    add_new_user,
    build_verify_buttons,
    check_access,
    check_verification,
    default_caption,
    esc,
    get_size,
    iter_channel_messages,
    mark_verified,
    schedule_delete,
    send_file_to_user,
    temp,
)

logger = logging.getLogger(__name__)

BATCH_FILES: dict[str, list] = {}


def home_buttons() -> InlineKeyboardMarkup:
    rows = [
        [
            InlineKeyboardButton(
                "➕ Add me to your group",
                url=f"https://t.me/{temp.U_NAME}?startgroup=true",
            )
        ],
        [
            InlineKeyboardButton("ℹ️ Help", callback_data="help"),
            InlineKeyboardButton("😊 About", callback_data="about"),
        ],
    ]
    extra = []
    if UPDATE_CHANNEL:
        extra.append(InlineKeyboardButton("📢 Updates", url=UPDATE_CHANNEL))
    if SUPPORT_CHAT:
        extra.append(InlineKeyboardButton("💬 Support", url=SUPPORT_CHAT))
    if extra:
        rows.append(extra)
    return InlineKeyboardMarkup(rows)


async def send_home(message) -> None:
    await message.reply_text(
        script.START_TXT.format(
            mention=message.from_user.mention,
            username=esc(temp.U_NAME),
            name=esc(temp.B_NAME),
        ),
        reply_markup=home_buttons(),
        disable_web_page_preview=True,
    )


async def force_sub_prompt(client, message, payload: str | None) -> None:
    try:
        link = await client.create_chat_invite_link(AUTH_CHANNEL)
        invite = link.invite_link
    except ChatAdminRequired:
        logger.error("Bot must be an admin in AUTH_CHANNEL to create invite links")
        await message.reply_text(
            "Force-subscribe is misconfigured. Please contact support."
        )
        return
    except Exception:
        logger.exception("Could not create the force-sub invite link")
        await message.reply_text("Force-subscribe is temporarily unavailable.")
        return

    buttons = [[InlineKeyboardButton("📢 Join channel", url=invite)]]
    if payload:
        buttons.append(
            [
                InlineKeyboardButton(
                    "✅ Claim access", callback_data=f"recheck:{payload}"
                )
            ]
        )
    else:
        buttons.append(
            [InlineKeyboardButton("✅ Claim access", callback_data="recheck:start")]
        )
    await message.reply_text(
        script.FORCE_SUB_TEXT, reply_markup=InlineKeyboardMarkup(buttons)
    )


@Client.on_message(filters.command("start") & filters.incoming & filters.private)
async def start_command(client, message):
    await add_new_user(client, message.from_user)
    user_id = message.from_user.id

    allowed, reason = await check_access(client, user_id, require_subscription=False)
    if not allowed and reason == "banned":
        return
    if not allowed and reason == "maintenance":
        return await message.reply_text(
            "🛠 The bot is under maintenance. Please try again later."
        )

    payload = message.command[1] if len(message.command) > 1 else None

    # Verification deep link: /start vf_<token>
    if payload and payload.startswith("vf_"):
        token = payload[3:]
        record = await consume_verify_token(user_id, token)
        if not record:
            return await message.reply_text(
                "<b>This verification link is invalid or expired.</b>"
            )
        await mark_verified(client, user_id)
        await message.reply_text(
            script.VERIFY_SUC.format(
                mention=message.from_user.mention, hours=VERIFY_HOURS
            )
        )
        if record.get("payload"):
            return await deliver_by_ref(client, message, record["payload"])
        return

    if AUTH_CHANNEL:
        allowed, reason = await check_access(client, user_id)
        if not allowed and reason == "subscribe":
            return await force_sub_prompt(client, message, payload)

    if not payload or payload in ("start", "help", "subscribe", "okay", "error"):
        return await send_home(message)

    if payload.startswith("BATCH-"):
        return await send_batch(client, message, payload.split("-", 1)[1])
    if payload.startswith("DSTORE-"):
        return await send_dstore(client, message, payload.split("-", 1)[1])
    if payload.startswith("f_"):
        return await deliver_by_ref(client, message, payload[2:])

    await send_home(message)


async def deliver_by_ref(client, message, ref_key: str):
    file_unique_id = await resolve_file_ref(ref_key)
    if not file_unique_id:
        return await message.reply_text(
            "<b>This link expired. Please search again.</b>"
        )

    file = await get_file_details(file_unique_id)
    if not file:
        return await message.reply_text(
            "<b>That file is no longer in the database.</b>"
        )

    user_id = message.from_user.id
    if IS_VERIFY and not await check_verification(user_id):
        buttons = await build_verify_buttons(user_id, ref_key)
        return await message.reply_text(
            script.VERIFY_MSG.format(
                mention=message.from_user.mention, hours=VERIFY_HOURS
            ),
            reply_markup=InlineKeyboardMarkup(buttons),
            disable_web_page_preview=True,
        )

    caption = default_caption(file)
    try:
        sent = await send_file_to_user(
            client,
            user_id,
            file,
            protect=PROTECT_CONTENT,
            caption=caption,
        )
    except Exception:
        logger.exception("File delivery failed: user=%s ref=%s", user_id, ref_key)
        return await message.reply_text(
            "<b>Delivery failed.</b>\nThe stored Telegram file may be unavailable."
        )

    await message.reply_text(
        f"✅ Sent <code>{esc(file.file_name)}</code>\n"
        f"Size: <code>{esc(get_size(file.file_size))}</code>"
    )
    if DELETE_DELAY:
        await schedule_delete(sent, DELETE_DELAY)


async def send_batch(client, message, batch_id: str):
    status = await message.reply_text("Preparing the batch…")
    records = BATCH_FILES.get(batch_id)

    if records is None:
        try:
            path = await client.download_media(batch_id)
            if not path:
                raise ValueError("Could not download batch manifest")
            try:
                raw_json = await asyncio.to_thread(
                    Path(path).read_text, encoding="utf-8"
                )
                records = json.loads(raw_json)
            finally:
                try:
                    os.remove(path)
                except OSError:
                    pass
        except Exception:
            logger.exception("Legacy batch manifest could not be loaded")
            return await status.edit_text(
                "This batch link is invalid, expired or too old."
            )

        if not isinstance(records, list):
            return await status.edit_text("Invalid batch manifest.")
        BATCH_FILES[batch_id] = records

    sent_count = 0
    for record in records[:100]:
        file_id = record.get("file_id")
        if not file_id:
            continue

        title = str(record.get("title") or "Unknown")
        size = get_size(record.get("size") or 0)
        raw_caption = str(record.get("caption") or "")

        try:
            caption = BATCH_FILE_CAPTION.format(
                file_name=esc(title),
                file_size=esc(size),
                file_caption=esc(raw_caption),
            )
        except (KeyError, IndexError, ValueError):
            caption = f"<code>{esc(title)}</code>"

        try:
            sent = await client.send_cached_media(
                chat_id=message.from_user.id,
                file_id=file_id,
                caption=caption[:1024],
                protect_content=bool(record.get("protect", PROTECT_CONTENT)),
            )
            sent_count += 1
            if DELETE_DELAY:
                await schedule_delete(sent, DELETE_DELAY)
        except FloodWait as error:
            await client.sleep(error.value)
            try:
                sent = await client.send_cached_media(
                    chat_id=message.from_user.id,
                    file_id=file_id,
                    caption=caption[:1024],
                    protect_content=bool(record.get("protect", PROTECT_CONTENT)),
                )
                sent_count += 1
                if DELETE_DELAY:
                    await schedule_delete(sent, DELETE_DELAY)
            except Exception:
                logger.exception("Batch item retry failed")
        except Exception:
            logger.exception("Batch item failed")
        await client.sleep(0.4)

    await status.edit_text(f"Batch complete. Sent {sent_count} file(s).")


async def send_dstore(client, message, encoded: str):
    status = await message.reply_text("Preparing stored messages…")
    try:
        decoded = base64.urlsafe_b64decode(encoded + "=" * (-len(encoded) % 4)).decode(
            "utf-8"
        )
        parts = decoded.split("_", 3)
        if len(parts) < 3:
            raise ValueError("Malformed DSTORE payload")

        first_id = int(parts[0])
        last_id = int(parts[1])
        chat_id = int(parts[2])
        protected = parts[3] == "/pbatch" if len(parts) == 4 else PROTECT_CONTENT
    except (ValueError, UnicodeDecodeError):
        return await status.edit_text("Invalid stored-message link.")

    if abs(last_id - first_id) > 500:
        return await status.edit_text("A stored batch cannot exceed 500 messages.")

    sent_count = 0
    async for source in iter_channel_messages(
        client,
        chat_id,
        first_id,
        last_id,
    ):
        try:
            if source.media:
                media = getattr(source, source.media.value, None)
                file_name = getattr(media, "file_name", "") or "Unknown"
                file_size = get_size(getattr(media, "file_size", 0))
                raw_caption = source.caption or ""

                try:
                    caption = BATCH_FILE_CAPTION.format(
                        file_name=esc(file_name),
                        file_size=esc(file_size),
                        file_caption=esc(raw_caption),
                    )
                except (KeyError, IndexError, ValueError):
                    caption = f"<code>{esc(file_name)}</code>"

                sent = await source.copy(
                    message.chat.id,
                    caption=caption[:1024],
                    protect_content=protected,
                )
            else:
                sent = await source.copy(
                    message.chat.id,
                    protect_content=protected,
                )

            sent_count += 1
            if DELETE_DELAY:
                await schedule_delete(sent, DELETE_DELAY)
        except FloodWait as error:
            await client.sleep(error.value)
            try:
                if source.media:
                    sent = await source.copy(
                        message.chat.id,
                        caption=caption[:1024],
                        protect_content=protected,
                    )
                else:
                    sent = await source.copy(
                        message.chat.id,
                        protect_content=protected,
                    )
                sent_count += 1
                if DELETE_DELAY:
                    await schedule_delete(sent, DELETE_DELAY)
            except Exception:
                logger.exception("Stored-message retry failed")
        except Exception:
            logger.exception(
                "Could not copy source message %s from %s",
                source.id,
                chat_id,
            )

        await client.sleep(0.35)

    await status.edit_text(f"Stored batch complete. Sent {sent_count} message(s).")


@Client.on_callback_query(filters.regex(r"^recheck:"))
async def recheck_subscription(client, query):
    payload = query.data.split(":", 1)[1]

    allowed, reason = await check_access(
        client,
        query.from_user.id,
        require_subscription=True,
    )
    if not allowed:
        if reason == "subscribe":
            return await query.answer(
                "You have not joined the required channel yet.",
                show_alert=True,
            )
        if reason == "maintenance":
            return await query.answer(
                "The bot is under maintenance.",
                show_alert=True,
            )
        return await query.answer("Access denied.", show_alert=True)

    await query.answer("Access confirmed.", show_alert=True)

    if payload == "start":
        try:
            await query.message.edit_text(
                script.START_TXT.format(
                    mention=query.from_user.mention,
                    username=esc(temp.U_NAME),
                    name=esc(temp.B_NAME),
                ),
                reply_markup=home_buttons(),
                disable_web_page_preview=True,
            )
        except Exception:
            await client.send_message(
                query.from_user.id,
                script.START_TXT.format(
                    mention=query.from_user.mention,
                    username=esc(temp.U_NAME),
                    name=esc(temp.B_NAME),
                ),
                reply_markup=home_buttons(),
                disable_web_page_preview=True,
            )
        return

    if payload.startswith("f_"):
        payload = payload[2:]

    file_unique_id = await resolve_file_ref(payload)
    if not file_unique_id:
        return await client.send_message(
            query.from_user.id,
            "This file button expired. Search again.",
        )

    file = await get_file_details(file_unique_id)
    if not file:
        return await client.send_message(
            query.from_user.id,
            "That file is no longer available.",
        )

    if IS_VERIFY and not await check_verification(query.from_user.id):
        buttons = await build_verify_buttons(query.from_user.id, payload)
        return await client.send_message(
            query.from_user.id,
            script.VERIFY_MSG.format(
                mention=query.from_user.mention,
                hours=VERIFY_HOURS,
            ),
            reply_markup=InlineKeyboardMarkup(buttons),
        )

    try:
        sent = await send_file_to_user(
            client,
            query.from_user.id,
            file,
            protect=PROTECT_CONTENT,
            caption=default_caption(file),
        )
        if DELETE_DELAY:
            await schedule_delete(sent, DELETE_DELAY)
    except Exception:
        logger.exception("Delivery after subscription check failed")
        await client.send_message(
            query.from_user.id,
            "Delivery failed. Please search for the file again.",
        )


@Client.on_callback_query(filters.regex(r"^(help|about|home)$"))
async def navigation_callbacks(client, query):
    if query.data == "help":
        text = script.HELP_TXT
        buttons = InlineKeyboardMarkup(
            [[InlineKeyboardButton("⬅️ Back", callback_data="home")]]
        )
    elif query.data == "about":
        text = script.ABOUT_TXT.format(
            name=esc(temp.B_NAME),
            version=BOT_VERSION,
        )
        buttons = InlineKeyboardMarkup(
            [[InlineKeyboardButton("⬅️ Back", callback_data="home")]]
        )
    else:
        text = script.START_TXT.format(
            mention=query.from_user.mention,
            username=esc(temp.U_NAME),
            name=esc(temp.B_NAME),
        )
        buttons = home_buttons()

    try:
        await query.message.edit_text(
            text,
            reply_markup=buttons,
            disable_web_page_preview=True,
        )
    except Exception:
        await client.send_message(
            query.from_user.id,
            text,
            reply_markup=buttons,
            disable_web_page_preview=True,
        )
    await query.answer()


@Client.on_message(filters.command("help") & filters.private)
async def help_command(client, message):
    await message.reply_text(script.HELP_TXT)


@Client.on_message(filters.command("about") & filters.private)
async def about_command(client, message):
    await message.reply_text(
        script.ABOUT_TXT.format(
            name=esc(temp.B_NAME),
            version=BOT_VERSION,
        )
    )


@Client.on_message(
    filters.command(["batch", "pbatch"]) & filters.user(ADMINS) & filters.private
)
async def create_stored_batch_link(client, message):
    """Usage: /batch <channel_id> <first_message_id> <last_message_id>."""
    if len(message.command) != 4:
        return await message.reply_text(
            "Usage: <code>/batch channel_id first_message_id last_message_id</code>\n"
            "Use <code>/pbatch</code> for protected delivery."
        )

    try:
        chat_id = int(message.command[1])
        first_id = int(message.command[2])
        last_id = int(message.command[3])
    except ValueError:
        return await message.reply_text("All three arguments must be numeric.")

    if abs(last_id - first_id) > 500:
        return await message.reply_text("A batch cannot exceed 500 messages.")

    mode = "/pbatch" if message.command[0].lower() == "pbatch" else "batch"
    raw = f"{first_id}_{last_id}_{chat_id}_{mode}".encode()
    encoded = base64.urlsafe_b64encode(raw).decode("ascii").rstrip("=")
    link = f"https://t.me/{temp.U_NAME}?start=DSTORE-{encoded}"

    if len(encoded) > 56:
        return await message.reply_text(
            "The generated Telegram start payload is too long. "
            "Use shorter positive message IDs or create a manifest batch."
        )

    await message.reply_text(
        f"<b>Batch link</b>\n<code>{esc(link)}</code>",
        disable_web_page_preview=True,
    )
