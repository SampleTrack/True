"""Private message search and pagination handlers."""

from __future__ import annotations

import asyncio
import logging
import re

from pyrogram import Client, filters
from pyrogram.errors import MessageNotModified
from pyrogram.types import InlineKeyboardButton, InlineKeyboardMarkup

from app.config import get_settings
from app.db.media import get_search_results
from app.db.sessions import (
    create_search_session,
    get_search_session,
    store_spell_options,
)
from app.services.access import check_access, touch_user
from app.services.deletion import schedule_delete
from app.services.formatting import esc, normalise_query
from app.services.search import (
    build_file_buttons,
    build_pagination_row,
    find_spell_suggestions,
)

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


async def render_private_results(
    client,
    source_message,
    search_text: str,
    *,
    status_message=None,
    offset: int = 0,
    session_id: str | None = None,
) -> None:
    cfg = get_settings()
    files, next_offset, total = await get_search_results(
        search_text,
        max_results=cfg.search_page_size,
        offset=offset,
    )

    if not files:
        if offset:
            await _send_or_edit(source_message, status_message, "No more files were found.")
            return

        suggestions = await find_spell_suggestions(search_text)
        if suggestions:
            session_id = await create_search_session(
                user_id=source_message.from_user.id,
                chat_id=source_message.chat.id,
                query=search_text,
            )
            await store_spell_options(session_id, suggestions)

            buttons = [
                [
                    InlineKeyboardButton(
                        suggestion[:55],
                        callback_data=f"pspell:{session_id}:{index}",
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
            if cfg.delete_delay:
                await schedule_delete(sent, cfg.delete_delay)
            return

        sent = await _send_or_edit(
            source_message,
            status_message,
            f"No files found for <code>{esc(search_text)}</code>.",
        )
        if cfg.delete_delay:
            await schedule_delete(sent, min(60, cfg.delete_delay))
        return

    if session_id:
        buttons = await build_file_buttons(files, single_button=True)
    else:
        buttons, session_id = await asyncio.gather(
            build_file_buttons(files, single_button=True),
            create_search_session(
                user_id=source_message.from_user.id,
                chat_id=source_message.chat.id,
                query=search_text,
            ),
        )

    buttons.append(
        build_pagination_row(
            prefix="ppage",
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
        f"<b>Results for:</b> <code>{esc(search_text)}</code>\nFound: <code>{total}</code>",
        reply_markup=InlineKeyboardMarkup(buttons),
    )

    if cfg.delete_delay:
        await schedule_delete(sent, cfg.delete_delay)


@Client.on_message(
    filters.private & filters.incoming & filters.text & ~filters.regex(r"^[!/.,]")
)
async def private_search_handler(client, message) -> None:
    cfg = get_settings()
    if not cfg.pm_search or not message.from_user:
        return

    search_text = normalise_query(message.text, max_length=cfg.max_query_length)
    if (
        len(search_text) < 2
        or search_text.casefold() in IGNORE_TEXTS
        or URL_RE.search(search_text)
    ):
        return

    allowed, reason = await check_access(
        client,
        message.from_user.id,
        require_subscription=True,
        whitelist_only=cfg.pm_search_whitelist_only,
    )
    if not allowed:
        replies = {
            "banned": "You are banned from using this bot.",
            "maintenance": "🛠 The bot is under maintenance.",
            "not_authorised": "Private search is restricted.",
            "subscribe": "Join the required channel, then use /start again.",
        }
        await message.reply_text(replies.get(reason or "", "Access denied."))
        return

    await touch_user(
        message.from_user.id,
        message.from_user.first_name or message.from_user.username,
    )

    await render_private_results(client, message, search_text)


@Client.on_callback_query(filters.regex(r"^ppage:"))
async def private_pagination(client, query) -> None:
    cfg = get_settings()
    parts = query.data.split(":", 2)
    if len(parts) != 3 or not parts[2].isdigit():
        await query.answer("Invalid page button.", show_alert=True)
        return

    session = await get_search_session(parts[1])
    if not session:
        await query.answer("This search expired. Search again.", show_alert=True)
        return

    if int(session.get("user_id", 0)) != query.from_user.id:
        await query.answer("This search belongs to another user.", show_alert=True)
        return

    offset = int(parts[2])
    files, next_offset, total = await get_search_results(
        session["query"],
        file_type=session.get("file_type"),
        max_results=cfg.search_page_size,
        offset=offset,
    )
    if not files:
        await query.answer("No more files.", show_alert=True)
        return

    buttons = await build_file_buttons(files, single_button=True)
    buttons.append(
        build_pagination_row(
            prefix="ppage",
            session_id=parts[1],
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


@Client.on_callback_query(filters.regex(r"^pspell:"))
async def private_spell_callback(client, query) -> None:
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

    buttons = await build_file_buttons(files, single_button=True)
    new_session = await create_search_session(
        user_id=query.from_user.id,
        chat_id=query.message.chat.id,
        query=search_text,
    )
    buttons.append(
        build_pagination_row(
            prefix="ppage",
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
