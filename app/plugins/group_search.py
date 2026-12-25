"""Group search, moderation (links/forwards/media/spam), and file delivery."""

from __future__ import annotations

import asyncio
import logging
import re

from pyrogram import Client, enums, filters
from pyrogram.errors import MessageNotModified, UserIsBlocked
from pyrogram.types import InlineKeyboardButton, InlineKeyboardMarkup

from app.config import get_settings
from app.db.media import get_file_details, get_search_results
from app.db.sessions import (
    create_search_session,
    get_search_session,
    resolve_file_ref,
    store_spell_options,
)
from app.services.access import (
    SPAM_CACHE,
    bot_can_delete,
    check_access,
    get_chat_settings,
    is_chat_admin,
    touch_chat,
    touch_user,
)
from app.services.deletion import schedule_delete
from app.services.formatting import esc, normalise_query
from app.services.search import (
    build_file_buttons,
    build_pagination_row,
    find_spell_suggestions,
)
from app.services.verification import build_verify_buttons, check_verification
from app.texts import Templates

logger = logging.getLogger(__name__)

IGNORE_TEXTS = frozenset(
    {
        "hi",
        "hello",
        "hey",
        "ok",
        "okay",
        "hmm",
        "thanks",
        "thank you",
        "good morning",
        "good night",
        "yes",
        "no",
        "lol",
    }
)
URL_RE = re.compile(r"(?i)\b(?:https?://|www\.|t\.me/|telegram\.me/)\S+")


async def _send_or_edit(source_message, status_message, text: str, reply_markup=None):
    if status_message is not None:
        return await status_message.edit_text(text, reply_markup=reply_markup)
    return await source_message.reply_text(text, reply_markup=reply_markup)


async def render_group_results(
    client,
    source_message,
    query_text: str,
    *,
    status_message=None,
    offset: int = 0,
    session_id: str | None = None,
) -> None:
    cfg = get_settings()
    settings, (files, next_offset, total) = await asyncio.gather(
        get_chat_settings(source_message.chat.id),
        get_search_results(
            query_text,
            max_results=cfg.search_page_size,
            offset=offset,
        ),
    )
    auto_delete = bool(settings.get("auto_delete", True)) and cfg.delete_delay > 0

    if not files:
        if offset:
            await _send_or_edit(source_message, status_message, "No more files were found.")
            return

        if settings.get("spell_check", True):
            suggestions = await find_spell_suggestions(query_text)
            if suggestions:
                session_id = await create_search_session(
                    user_id=source_message.from_user.id,
                    chat_id=source_message.chat.id,
                    query=query_text,
                )
                await store_spell_options(session_id, suggestions)
                buttons = [
                    [
                        InlineKeyboardButton(
                            text=suggestion[:55],
                            callback_data=f"gspell:{session_id}:{index}",
                        )
                    ]
                    for index, suggestion in enumerate(suggestions)
                ]
                buttons.append([InlineKeyboardButton("Close", callback_data="close_result")])
                sent = await _send_or_edit(
                    source_message,
                    status_message,
                    "<b>No exact match.</b>\nDid you mean one of these?",
                    reply_markup=InlineKeyboardMarkup(buttons),
                )
                if auto_delete:
                    await schedule_delete(sent, cfg.delete_delay)
                return

        sent = await _send_or_edit(
            source_message,
            status_message,
            f"No files found for <code>{esc(query_text)}</code>.",
        )
        if auto_delete:
            await schedule_delete(sent, min(60, cfg.delete_delay))
        return

    if session_id:
        buttons = await build_file_buttons(
            files, single_button=bool(settings.get("button", True))
        )
    else:
        buttons, session_id = await asyncio.gather(
            build_file_buttons(files, single_button=bool(settings.get("button", True))),
            create_search_session(
                user_id=source_message.from_user.id,
                chat_id=source_message.chat.id,
                query=query_text,
            ),
        )

    buttons.append(
        build_pagination_row(
            prefix="gpage",
            session_id=session_id,
            offset=offset,
            next_offset=next_offset,
            total=total,
            page_size=cfg.search_page_size,
        )
    )

    sent = await _send_or_edit(
        source_message,
        status_message,
        f"<b>Results for:</b> <code>{esc(query_text)}</code>\nFound: <code>{total}</code>",
        reply_markup=InlineKeyboardMarkup(buttons),
    )

    if auto_delete:
        await schedule_delete(sent, cfg.delete_delay)
    if cfg.delete_user_query and await bot_can_delete(client, source_message.chat.id):
        await schedule_delete(source_message, cfg.delete_delay if auto_delete else 0)


@Client.on_message(filters.group & filters.incoming & (filters.forwarded | filters.media))
async def group_moderation_handler(client, message) -> None:
    """Enforce per-group delete_forwards and delete_media settings for non-admins."""
    if not message.from_user:
        return
    cfg = get_settings()
    if cfg.auth_groups and message.chat.id not in cfg.auth_groups:
        return

    settings = await get_chat_settings(message.chat.id)
    should_delete = (
        bool(message.forward_date) and settings.get("delete_forwards", False)
    ) or (bool(message.media) and settings.get("delete_media", False))
    if not should_delete:
        return

    if await is_chat_admin(client, message.chat.id, message.from_user.id):
        return
    if await bot_can_delete(client, message.chat.id):
        await schedule_delete(message)


@Client.on_message(
    filters.group & filters.incoming & filters.text & ~filters.regex(r"^[!/.,]")
)
async def group_search_handler(client, message) -> None:
    cfg = get_settings()
    if not cfg.group_search or not message.from_user:
        return

    if cfg.auth_groups and message.chat.id not in cfg.auth_groups:
        return

    text = normalise_query(message.text, max_length=cfg.max_query_length)
    if len(text) < 2 or text.casefold() in IGNORE_TEXTS:
        return

    user_id = message.from_user.id
    allowed, reason = await check_access(client, user_id, require_subscription=False)
    if not allowed:
        if reason == "maintenance":
            reply = await message.reply_text("🛠 The bot is under maintenance.")
            if cfg.delete_delay:
                await schedule_delete(reply, min(60, cfg.delete_delay))
        return

    await asyncio.gather(
        touch_user(user_id, message.from_user.first_name or message.from_user.username),
        touch_chat(message.chat.id, message.chat.title, message.chat.username),
    )

    settings = await get_chat_settings(message.chat.id)
    user_is_admin = await is_chat_admin(client, message.chat.id, user_id)

    if not user_is_admin:
        if URL_RE.search(text):
            if settings.get("delete_links", True) and await bot_can_delete(
                client, message.chat.id
            ):
                await schedule_delete(message)
            return

        spam_key = (message.chat.id, user_id)
        previous = SPAM_CACHE.get(spam_key)
        count = (
            int(previous["count"]) + 1
            if previous and previous["text"] == text.casefold()
            else 1
        )
        SPAM_CACHE[spam_key] = {"text": text.casefold(), "count": count}

        if count >= 3:
            if await bot_can_delete(client, message.chat.id):
                await schedule_delete(message)
            return

    await render_group_results(client, message, text)


@Client.on_callback_query(filters.regex(r"^gpage:"))
async def group_pagination(client, query) -> None:
    cfg = get_settings()
    parts = query.data.split(":", 2)
    if len(parts) != 3 or not parts[2].isdigit():
        await query.answer("Invalid page button.", show_alert=True)
        return

    session_id = parts[1]
    offset = int(parts[2])
    session = await get_search_session(session_id)

    if not session:
        await query.answer("This search session expired. Search again.", show_alert=True)
        return

    if int(session.get("user_id", 0)) != query.from_user.id:
        await query.answer("This search belongs to another user.", show_alert=True)
        return

    files, next_offset, total = await get_search_results(
        session["query"],
        file_type=session.get("file_type"),
        max_results=cfg.search_page_size,
        offset=offset,
    )
    if not files:
        await query.answer("No more files found.", show_alert=True)
        return

    settings = await get_chat_settings(query.message.chat.id)
    buttons = await build_file_buttons(files, single_button=bool(settings.get("button", True)))
    buttons.append(
        build_pagination_row(
            prefix="gpage",
            session_id=session_id,
            offset=offset,
            next_offset=next_offset,
            total=total,
            page_size=cfg.search_page_size,
        )
    )

    try:
        await query.message.edit_reply_markup(InlineKeyboardMarkup(buttons))
    except MessageNotModified:
        pass
    await query.answer()


@Client.on_callback_query(filters.regex(r"^gspell:"))
async def group_spell_callback(client, query) -> None:
    cfg = get_settings()
    parts = query.data.split(":", 2)
    if len(parts) != 3 or not parts[2].isdigit():
        await query.answer("Invalid suggestion.", show_alert=True)
        return

    session = await get_search_session(parts[1])
    if not session:
        await query.answer("This suggestion expired.", show_alert=True)
        return

    if int(session.get("user_id", 0)) != query.from_user.id:
        await query.answer("This search belongs to another user.", show_alert=True)
        return

    options = session.get("spell_options") or []
    index = int(parts[2])
    if index >= len(options):
        await query.answer("Invalid suggestion.", show_alert=True)
        return

    search_text = options[index]
    await query.answer("Searching…")
    await query.message.edit_text("<b>🔍 Searching…</b>")

    files, next_offset, total = await get_search_results(
        search_text,
        max_results=cfg.search_page_size,
        offset=0,
    )
    if not files:
        await query.message.edit_text(f"No files found for <code>{esc(search_text)}</code>.")
        return

    settings = await get_chat_settings(query.message.chat.id)
    buttons = await build_file_buttons(files, single_button=bool(settings.get("button", True)))
    new_session = await create_search_session(
        user_id=query.from_user.id,
        chat_id=query.message.chat.id,
        query=search_text,
    )
    buttons.append(
        build_pagination_row(
            prefix="gpage",
            session_id=new_session,
            offset=0,
            next_offset=next_offset,
            total=total,
            page_size=cfg.search_page_size,
        )
    )

    await query.message.edit_text(
        f"<b>Results for:</b> <code>{esc(search_text)}</code>",
        reply_markup=InlineKeyboardMarkup(buttons),
    )


@Client.on_callback_query(filters.regex(r"^file:"))
async def file_delivery_callback(client, query) -> None:
    cfg = get_settings()
    reference = query.data.split(":", 1)[1]
    user_id = query.from_user.id

    allowed, reason = await check_access(client, user_id, require_subscription=True)
    if not allowed:
        messages = {
            "banned": "You are banned from this bot.",
            "maintenance": "The bot is under maintenance.",
            "not_authorised": "You are not authorised.",
            "subscribe": "Join the required channel and try again.",
        }
        await query.answer(messages.get(reason or "", "Access denied."), show_alert=True)
        return

    file_unique_id = await resolve_file_ref(reference)
    if not file_unique_id:
        await query.answer("This file button expired. Search again.", show_alert=True)
        return

    file = await get_file_details(file_unique_id)
    if not file:
        await query.answer("This file no longer exists.", show_alert=True)
        return

    if cfg.is_verify and not await check_verification(user_id):
        buttons = await build_verify_buttons(user_id, reference)
        try:
            await client.send_message(
                user_id,
                Templates.VERIFY_MSG.format(
                    mention=query.from_user.mention,
                    hours=cfg.verify_hours,
                ),
                reply_markup=InlineKeyboardMarkup(buttons),
            )
        except UserIsBlocked:
            await query.answer(
                "Start and unblock the bot in private chat first.", show_alert=True
            )
            return
        except Exception:
            logger.exception("Could not send verification prompt")
            await query.answer("Open the bot in private chat first.", show_alert=True)
            return

        await query.answer("Verification required. Check your private chat.", show_alert=True)
        return

    protect = cfg.protect_content
    if query.message and query.message.chat.type in (
        enums.ChatType.GROUP,
        enums.ChatType.SUPERGROUP,
    ):
        settings = await get_chat_settings(query.message.chat.id)
        protect = bool(settings.get("file_secure", cfg.protect_content))

    from app.services.delivery import deliver_file
    from app.services.formatting import get_size

    chat_title = (
        query.message.chat.title
        if query.message and query.message.chat and query.message.chat.title
        else "Private"
    )
    try:
        sent, sent_to_channel = await deliver_file(
            client,
            user_id=user_id,
            mention=query.from_user.mention,
            chat_title=chat_title,
            file=file,
            protect=protect,
        )
        if sent_to_channel:
            file_url = getattr(sent, "link", None) or cfg.file_forward
            minutes = max(1, cfg.delete_delay // 60) if cfg.delete_delay else 0
            text = Templates.FILE_MSG.format(
                mention=query.from_user.mention,
                file_name=esc(file.file_name),
                file_size=esc(get_size(file.file_size)),
                minutes=minutes,
            )
            markup = (
                InlineKeyboardMarkup([[InlineKeyboardButton("📥 Get File", url=file_url)]])
                if file_url
                else None
            )
            notice = await query.message.reply_text(
                text,
                reply_markup=markup,
                disable_web_page_preview=True,
            )
            if cfg.delete_delay:
                await schedule_delete(notice, cfg.delete_delay)
            await query.answer("File sent to channel!")
        else:
            await query.answer("File sent in private chat.", show_alert=True)
    except UserIsBlocked:
        await query.answer("Start and unblock the bot in private chat first.", show_alert=True)
    except Exception:
        logger.exception("Delivery failed: user=%s file=%s", user_id, file_unique_id)
        await query.answer("Delivery failed. The stored file may be stale.", show_alert=True)


@Client.on_callback_query(filters.regex(r"^(noop|close_result)$"))
async def passive_callbacks(client, query) -> None:
    if query.data == "close_result":
        await schedule_delete(query.message)
    else:
        await query.answer()
