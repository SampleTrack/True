"""Core bot commands: /start, /help, /about, /batch, /pbatch, and delivery callbacks."""

from __future__ import annotations

import base64
import json
import logging
import os

from cachetools import TTLCache
from pyrogram import Client, filters
from pyrogram.errors import ChatAdminRequired, FloodWait
from pyrogram.types import InlineKeyboardButton, InlineKeyboardMarkup

from app import __version__
from app.config import get_settings
from app.db.media import get_file_details
from app.db.sessions import consume_verify_token, resolve_file_ref
from app.plugins.filters import admin_only
from app.services.access import add_new_user, check_access
from app.services.deletion import schedule_delete
from app.services.delivery import iter_channel_messages
from app.services.formatting import esc, get_size
from app.services.verification import build_verify_buttons, check_verification, mark_verified
from app.state import state
from app.texts import Templates

logger = logging.getLogger(__name__)

BATCH_CACHE: TTLCache[str, list] = TTLCache(maxsize=128, ttl=3600)


def home_buttons() -> InlineKeyboardMarkup:
    cfg = get_settings()
    rows = [
        [
            InlineKeyboardButton(
                "➕ Add me to your group",
                url=f"https://t.me/{state.bot_username}?startgroup=true",
            )
        ],
        [
            InlineKeyboardButton("ℹ️ Help", callback_data="help"),
            InlineKeyboardButton("😊 About", callback_data="about"),
        ],
    ]
    extra = []
    if cfg.update_channel:
        extra.append(InlineKeyboardButton("📢 Updates", url=cfg.update_channel))
    if cfg.support_chat:
        extra.append(InlineKeyboardButton("💬 Support", url=cfg.support_chat))
    if extra:
        rows.append(extra)
    return InlineKeyboardMarkup(rows)


async def send_home(message) -> None:
    await message.reply_text(
        Templates.START_TXT.format(
            mention=message.from_user.mention,
            username=esc(state.bot_username),
            name=esc(state.bot_name),
        ),
        reply_markup=home_buttons(),
        disable_web_page_preview=True,
    )


async def force_sub_prompt(client, message, payload: str | None) -> None:
    auth_channel = get_settings().auth_channel
    try:
        link = await client.create_chat_invite_link(auth_channel)
        invite = link.invite_link
    except ChatAdminRequired:
        logger.error("Bot must be an admin in AUTH_CHANNEL to create invite links")
        await message.reply_text("Force-subscribe is misconfigured. Please contact support.")
        return
    except Exception:
        logger.exception("Could not create the force-sub invite link")
        await message.reply_text("Force-subscribe is temporarily unavailable.")
        return

    recheck = f"recheck:{payload}" if payload else "recheck:start"
    buttons = [
        [InlineKeyboardButton("📢 Join channel", url=invite)],
        [InlineKeyboardButton("✅ Claim access", callback_data=recheck)],
    ]
    await message.reply_text(
        Templates.FORCE_SUB_TEXT, reply_markup=InlineKeyboardMarkup(buttons)
    )


@Client.on_message(filters.command("start") & filters.incoming & filters.private)
async def start_command(client, message) -> None:
    await add_new_user(client, message.from_user)
    user_id = message.from_user.id

    allowed, reason = await check_access(client, user_id, require_subscription=False)
    if not allowed and reason == "banned":
        return
    if not allowed and reason == "maintenance":
        await message.reply_text("🛠 The bot is under maintenance. Please try again later.")
        return

    payload = message.command[1] if len(message.command) > 1 else None

    if payload and payload.startswith("vf_"):
        token = payload[3:]
        record = await consume_verify_token(user_id, token)
        if not record:
            await message.reply_text("<b>This verification link is invalid or expired.</b>")
            return
        await mark_verified(client, user_id)
        await message.reply_text(
            Templates.VERIFY_SUC.format(
                mention=message.from_user.mention,
                hours=get_settings().verify_hours,
            )
        )
        if record.get("payload"):
            await deliver_by_ref(client, message, record["payload"])
        return

    if get_settings().auth_channel:
        allowed, reason = await check_access(client, user_id)
        if not allowed and reason == "subscribe":
            await force_sub_prompt(client, message, payload)
            return

    if not payload or payload in ("start", "help", "subscribe", "okay", "error"):
        await send_home(message)
        return

    if payload.startswith("BATCH-"):
        await send_batch(client, message, payload.split("-", 1)[1])
        return
    if payload.startswith("DSTORE-"):
        await send_dstore(client, message, payload.split("-", 1)[1])
        return
    if payload.startswith("f_"):
        await deliver_by_ref(client, message, payload[2:])
        return

    await send_home(message)


async def deliver_by_ref(client, message, ref_key: str) -> None:
    cfg = get_settings()
    file_unique_id = await resolve_file_ref(ref_key)
    if not file_unique_id:
        await message.reply_text("<b>This link expired. Please search again.</b>")
        return

    file = await get_file_details(file_unique_id)
    if not file:
        await message.reply_text("<b>That file is no longer in the database.</b>")
        return

    user_id = message.from_user.id
    if cfg.is_verify and not await check_verification(user_id):
        buttons = await build_verify_buttons(user_id, ref_key)
        await message.reply_text(
            Templates.VERIFY_MSG.format(
                mention=message.from_user.mention,
                hours=cfg.verify_hours,
            ),
            reply_markup=InlineKeyboardMarkup(buttons),
            disable_web_page_preview=True,
        )
        return

    from app.services.delivery import deliver_file

    try:
        sent, sent_to_channel = await deliver_file(
            client,
            user_id=user_id,
            mention=message.from_user.mention,
            chat_title="Private",
            file=file,
            protect=cfg.protect_content,
        )
    except Exception:
        logger.exception("File delivery failed: user=%s ref=%s", user_id, ref_key)
        await message.reply_text(
            "<b>Delivery failed.</b>\nThe stored Telegram file may be unavailable."
        )
        return

    if sent_to_channel:
        file_url = getattr(sent, "link", None) or cfg.file_forward
        minutes = max(1, cfg.delete_delay // 60) if cfg.delete_delay else 0
        markup = (
            InlineKeyboardMarkup([[InlineKeyboardButton("📥 Get File", url=file_url)]])
            if file_url
            else None
        )
        notice = await message.reply_text(
            Templates.FILE_MSG.format(
                mention=message.from_user.mention,
                file_name=esc(file.file_name),
                file_size=esc(get_size(file.file_size)),
                minutes=minutes,
            ),
            reply_markup=markup,
            disable_web_page_preview=True,
        )
        if cfg.delete_delay:
            await schedule_delete(notice, cfg.delete_delay)
    else:
        await message.reply_text(
            f"✅ Sent <code>{esc(file.file_name)}</code>\n"
            f"Size: <code>{esc(get_size(file.file_size))}</code>"
        )


def _read_json_file(path: str) -> object:
    with open(path, encoding="utf-8") as file:
        return json.load(file)


async def send_batch(client, message, batch_id: str) -> None:
    import asyncio

    cfg = get_settings()
    status = await message.reply_text("Preparing the batch…")
    records = BATCH_CACHE.get(batch_id)

    if records is None:
        try:
            path = await client.download_media(batch_id)
            if not path:
                raise ValueError("Could not download batch manifest")
            try:
                records = await asyncio.to_thread(_read_json_file, path)
            finally:
                try:
                    os.remove(path)
                except OSError:
                    pass
        except Exception:
            logger.exception("Legacy batch manifest could not be loaded")
            await status.edit_text("This batch link is invalid, expired or too old.")
            return

        if not isinstance(records, list):
            await status.edit_text("Invalid batch manifest.")
            return
        BATCH_CACHE[batch_id] = records

    sent_count = 0
    for record in records[:100]:
        file_id = record.get("file_id")
        if not file_id:
            continue

        title = str(record.get("title") or "Unknown")
        size = get_size(record.get("size") or 0)
        raw_caption = str(record.get("caption") or "")

        try:
            caption = cfg.batch_file_caption.format(
                file_name=esc(title),
                file_size=esc(size),
                file_caption=esc(raw_caption),
            )
        except (KeyError, IndexError, ValueError):
            caption = f"<code>{esc(title)}</code>"

        protect = bool(record.get("protect", cfg.protect_content))
        try:
            sent = await client.send_cached_media(
                chat_id=message.from_user.id,
                file_id=file_id,
                caption=caption[:1024],
                protect_content=protect,
            )
            sent_count += 1
            if cfg.delete_delay:
                await schedule_delete(sent, cfg.delete_delay)
        except FloodWait as error:
            await client.sleep(error.value)
            try:
                sent = await client.send_cached_media(
                    chat_id=message.from_user.id,
                    file_id=file_id,
                    caption=caption[:1024],
                    protect_content=protect,
                )
                sent_count += 1
                if cfg.delete_delay:
                    await schedule_delete(sent, cfg.delete_delay)
            except Exception:
                logger.exception("Batch item retry failed")
        except Exception:
            logger.exception("Batch item failed")
        await client.sleep(0.4)

    await status.edit_text(f"Batch complete. Sent {sent_count} file(s).")


def _format_dstore_caption(source, template: str) -> str | None:
    if not source.media:
        return None
    media = getattr(source, source.media.value, None)
    file_name = getattr(media, "file_name", "") or "Unknown"
    file_size = get_size(getattr(media, "file_size", 0))
    raw_caption = source.caption or ""
    try:
        caption = template.format(
            file_name=esc(file_name),
            file_size=esc(file_size),
            file_caption=esc(raw_caption),
        )
    except (KeyError, IndexError, ValueError):
        caption = f"<code>{esc(file_name)}</code>"
    return caption[:1024]


async def send_dstore(client, message, encoded: str) -> None:
    cfg = get_settings()
    status = await message.reply_text("Preparing stored messages…")
    try:
        decoded = base64.urlsafe_b64decode(encoded + "=" * (-len(encoded) % 4)).decode("utf-8")
        parts = decoded.split("_", 3)
        if len(parts) < 3:
            raise ValueError("Malformed DSTORE payload")

        first_id = int(parts[0])
        last_id = int(parts[1])
        chat_id = int(parts[2])
        protected = parts[3] == "/pbatch" if len(parts) == 4 else cfg.protect_content
    except (ValueError, UnicodeDecodeError):
        await status.edit_text("Invalid stored-message link.")
        return

    if abs(last_id - first_id) > 500:
        await status.edit_text("A stored batch cannot exceed 500 messages.")
        return

    sent_count = 0
    async for source in iter_channel_messages(client, chat_id, first_id, last_id):
        caption = _format_dstore_caption(source, cfg.batch_file_caption)
        copy_kwargs = {"protect_content": protected}
        if caption is not None:
            copy_kwargs["caption"] = caption

        try:
            sent = await source.copy(message.chat.id, **copy_kwargs)
            sent_count += 1
            if cfg.delete_delay:
                await schedule_delete(sent, cfg.delete_delay)
        except FloodWait as error:
            await client.sleep(error.value)
            try:
                sent = await source.copy(message.chat.id, **copy_kwargs)
                sent_count += 1
                if cfg.delete_delay:
                    await schedule_delete(sent, cfg.delete_delay)
            except Exception:
                logger.exception("Stored-message retry failed")
        except Exception:
            logger.exception("Could not copy source message %s from %s", source.id, chat_id)

        await client.sleep(0.35)

    await status.edit_text(f"Stored batch complete. Sent {sent_count} message(s).")


@Client.on_callback_query(filters.regex(r"^recheck:"))
async def recheck_subscription(client, query) -> None:
    cfg = get_settings()
    payload = query.data.split(":", 1)[1]

    allowed, reason = await check_access(client, query.from_user.id, require_subscription=True)
    if not allowed:
        if reason == "subscribe":
            await query.answer(
                "You have not joined the required channel yet.", show_alert=True
            )
        elif reason == "maintenance":
            await query.answer("The bot is under maintenance.", show_alert=True)
        else:
            await query.answer("Access denied.", show_alert=True)
        return

    await query.answer("Access confirmed.", show_alert=True)

    if payload == "start":
        text = Templates.START_TXT.format(
            mention=query.from_user.mention,
            username=esc(state.bot_username),
            name=esc(state.bot_name),
        )
        try:
            await query.message.edit_text(
                text, reply_markup=home_buttons(), disable_web_page_preview=True
            )
        except Exception:
            await client.send_message(
                query.from_user.id,
                text,
                reply_markup=home_buttons(),
                disable_web_page_preview=True,
            )
        return

    if payload.startswith("f_"):
        payload = payload[2:]

    file_unique_id = await resolve_file_ref(payload)
    if not file_unique_id:
        await client.send_message(
            query.from_user.id, "This file button expired. Search again."
        )
        return

    file = await get_file_details(file_unique_id)
    if not file:
        await client.send_message(query.from_user.id, "That file is no longer available.")
        return

    if cfg.is_verify and not await check_verification(query.from_user.id):
        buttons = await build_verify_buttons(query.from_user.id, payload)
        await client.send_message(
            query.from_user.id,
            Templates.VERIFY_MSG.format(
                mention=query.from_user.mention,
                hours=cfg.verify_hours,
            ),
            reply_markup=InlineKeyboardMarkup(buttons),
        )
        return

    from app.services.delivery import deliver_file

    try:
        sent, sent_to_channel = await deliver_file(
            client,
            user_id=query.from_user.id,
            mention=query.from_user.mention,
            chat_title="Private",
            file=file,
            protect=cfg.protect_content,
        )
        if sent_to_channel:
            file_url = getattr(sent, "link", None) or cfg.file_forward
            minutes = max(1, cfg.delete_delay // 60) if cfg.delete_delay else 0
            markup = (
                InlineKeyboardMarkup([[InlineKeyboardButton("📥 Get File", url=file_url)]])
                if file_url
                else None
            )
            notice = await client.send_message(
                query.from_user.id,
                Templates.FILE_MSG.format(
                    mention=query.from_user.mention,
                    file_name=esc(file.file_name),
                    file_size=esc(get_size(file.file_size)),
                    minutes=minutes,
                ),
                reply_markup=markup,
                disable_web_page_preview=True,
            )
            if cfg.delete_delay:
                await schedule_delete(notice, cfg.delete_delay)
    except Exception:
        logger.exception("Delivery after subscription check failed")
        await client.send_message(
            query.from_user.id,
            "Delivery failed. Please search for the file again.",
        )


@Client.on_callback_query(filters.regex(r"^(help|about|home)$"))
async def navigation_callbacks(client, query) -> None:
    if query.data == "help":
        text = Templates.HELP_TXT
        buttons = InlineKeyboardMarkup(
            [[InlineKeyboardButton("⬅️ Back", callback_data="home")]]
        )
    elif query.data == "about":
        text = Templates.ABOUT_TXT.format(name=esc(state.bot_name), version=__version__)
        buttons = InlineKeyboardMarkup(
            [[InlineKeyboardButton("⬅️ Back", callback_data="home")]]
        )
    else:
        text = Templates.START_TXT.format(
            mention=query.from_user.mention,
            username=esc(state.bot_username),
            name=esc(state.bot_name),
        )
        buttons = home_buttons()

    try:
        await query.message.edit_text(
            text, reply_markup=buttons, disable_web_page_preview=True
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
async def help_command(client, message) -> None:
    await message.reply_text(Templates.HELP_TXT)


@Client.on_message(filters.command("about") & filters.private)
async def about_command(client, message) -> None:
    await message.reply_text(
        Templates.ABOUT_TXT.format(name=esc(state.bot_name), version=__version__)
    )


@Client.on_message(filters.command(["batch", "pbatch"]) & admin_only & filters.private)
async def create_stored_batch_link(client, message) -> None:
    """Usage: /batch <channel_id> <first_message_id> <last_message_id>."""
    if len(message.command) != 4:
        await message.reply_text(
            "Usage: <code>/batch channel_id first_message_id last_message_id</code>\n"
            "Use <code>/pbatch</code> for protected delivery."
        )
        return

    try:
        chat_id = int(message.command[1])
        first_id = int(message.command[2])
        last_id = int(message.command[3])
    except ValueError:
        await message.reply_text("All three arguments must be numeric.")
        return

    if abs(last_id - first_id) > 500:
        await message.reply_text("A batch cannot exceed 500 messages.")
        return

    mode = "/pbatch" if message.command[0].lower() == "pbatch" else "batch"
    raw = f"{first_id}_{last_id}_{chat_id}_{mode}".encode()
    encoded = base64.urlsafe_b64encode(raw).decode("ascii").rstrip("=")
    link = f"https://t.me/{state.bot_username}?start=DSTORE-{encoded}"

    if len(encoded) > 56:
        await message.reply_text(
            "The generated Telegram start payload is too long. "
            "Use shorter positive message IDs or create a manifest batch."
        )
        return

    await message.reply_text(
        f"<b>Batch link</b>\n<code>{esc(link)}</code>",
        disable_web_page_preview=True,
    )
