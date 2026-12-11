import logging
import math
import re

from pyrogram import Client, filters
from pyrogram.errors import MessageNotModified
from pyrogram.types import InlineKeyboardButton, InlineKeyboardMarkup

from database.ia_filterdb import get_search_results
from database.session_db import (
    create_search_session,
    get_search_session,
    store_spell_options,
)
from database.users_chats_db import db
from info import (
    DELETE_DELAY,
    PM_SEARCH,
    PM_SEARCH_WHITELIST_ONLY,
    SEARCH_PAGE_SIZE,
)
from plugins.gm_filter import (
    build_file_buttons,
    find_spell_suggestions,
)
from utils import (
    check_access,
    esc,
    normalise_query,
    schedule_delete,
)

logger = logging.getLogger(__name__)

IGNORE_TEXTS = {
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
URL_RE = re.compile(r"(?i)\b(?:https?://|www\.|t\.me/|telegram\.me/)\S+")


async def render_private_results(
    client,
    source_message,
    search_text: str,
    *,
    status_message=None,
    offset: int = 0,
    session_id: str | None = None,
):
    if status_message is None:
        status_message = await source_message.reply_text(
            "<b>🔍 Searching…</b>"
        )

    files, next_offset, total = await get_search_results(
        search_text,
        max_results=SEARCH_PAGE_SIZE,
        offset=offset,
    )

    if not files:
        if offset:
            return await status_message.edit_text(
                "No more files were found."
            )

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
            buttons.append(
                [
                    InlineKeyboardButton(
                        "Close",
                        callback_data="close_result",
                    )
                ]
            )

            await status_message.edit_text(
                "<b>No exact match.</b>\nDid you mean one of these?",
                reply_markup=InlineKeyboardMarkup(buttons),
            )
            if DELETE_DELAY:
                await schedule_delete(status_message, DELETE_DELAY)
            return

        await status_message.edit_text(
            f"No files found for <code>{esc(search_text)}</code>."
        )
        if DELETE_DELAY:
            await schedule_delete(status_message, min(60, DELETE_DELAY))
        return

    buttons = await build_file_buttons(files, True)

    if not session_id:
        session_id = await create_search_session(
            user_id=source_message.from_user.id,
            chat_id=source_message.chat.id,
            query=search_text,
        )

    total_pages = max(1, math.ceil(total / SEARCH_PAGE_SIZE))
    current_page = offset // SEARCH_PAGE_SIZE + 1
    navigation: list[InlineKeyboardButton] = []

    if offset > 0:
        navigation.append(
            InlineKeyboardButton(
                "⏪ Back",
                callback_data=f"ppage:{session_id}:{max(0, offset - SEARCH_PAGE_SIZE)}",
            )
        )

    navigation.append(
        InlineKeyboardButton(
            f"{current_page}/{total_pages}",
            callback_data="noop",
        )
    )

    if next_offset != "":
        navigation.append(
            InlineKeyboardButton(
                "Next ⏩",
                callback_data=f"ppage:{session_id}:{next_offset}",
            )
        )

    buttons.append(navigation)

    await status_message.edit_text(
        f"<b>Results for:</b> <code>{esc(search_text)}</code>\n"
        f"Found: <code>{total}</code>",
        reply_markup=InlineKeyboardMarkup(buttons),
    )

    if DELETE_DELAY:
        await schedule_delete(status_message, DELETE_DELAY)


@Client.on_message(
    filters.private
    & filters.incoming
    & filters.text
    & ~filters.regex(r"^[!/.,]")
)
async def private_search_handler(client, message):
    if not PM_SEARCH or not message.from_user:
        return

    allowed, reason = await check_access(
        client,
        message.from_user.id,
        require_subscription=True,
        whitelist_only=PM_SEARCH_WHITELIST_ONLY,
    )
    if not allowed:
        replies = {
            "banned": "You are banned from using this bot.",
            "maintenance": "🛠 The bot is under maintenance.",
            "not_authorised": "Private search is restricted.",
            "subscribe": "Join the required channel, then use /start again.",
        }
        return await message.reply_text(
            replies.get(reason, "Access denied.")
        )

    await db.upsert_user(
        message.from_user.id,
        message.from_user.first_name or message.from_user.username,
    )

    search_text = normalise_query(message.text)
    if (
        len(search_text) < 2
        or search_text.casefold() in IGNORE_TEXTS
        or URL_RE.search(search_text)
    ):
        return

    await render_private_results(client, message, search_text)


@Client.on_callback_query(filters.regex(r"^ppage:"))
async def private_pagination(client, query):
    parts = query.data.split(":", 2)
    if len(parts) != 3 or not parts[2].isdigit():
        return await query.answer("Invalid page button.", show_alert=True)

    session = await get_search_session(parts[1])
    if not session:
        return await query.answer(
            "This search expired. Search again.",
            show_alert=True,
        )

    if int(session.get("user_id", 0)) != query.from_user.id:
        return await query.answer(
            "This search belongs to another user.",
            show_alert=True,
        )

    offset = int(parts[2])
    files, next_offset, total = await get_search_results(
        session["query"],
        file_type=session.get("file_type"),
        max_results=SEARCH_PAGE_SIZE,
        offset=offset,
    )
    if not files:
        return await query.answer("No more files.", show_alert=True)

    buttons = await build_file_buttons(files, True)
    total_pages = max(1, math.ceil(total / SEARCH_PAGE_SIZE))
    current_page = offset // SEARCH_PAGE_SIZE + 1
    navigation: list[InlineKeyboardButton] = []

    if offset > 0:
        navigation.append(
            InlineKeyboardButton(
                "⏪ Back",
                callback_data=f"ppage:{parts[1]}:{max(0, offset - SEARCH_PAGE_SIZE)}",
            )
        )

    navigation.append(
        InlineKeyboardButton(
            f"{current_page}/{total_pages}",
            callback_data="noop",
        )
    )

    if next_offset != "":
        navigation.append(
            InlineKeyboardButton(
                "Next ⏩",
                callback_data=f"ppage:{parts[1]}:{next_offset}",
            )
        )

    buttons.append(navigation)

    try:
        await query.message.edit_reply_markup(
            InlineKeyboardMarkup(buttons)
        )
    except MessageNotModified:
        pass
    await query.answer()


@Client.on_callback_query(filters.regex(r"^pspell:"))
async def private_spell_callback(client, query):
    parts = query.data.split(":", 2)
    if len(parts) != 3 or not parts[2].isdigit():
        return await query.answer("Invalid suggestion.", show_alert=True)

    session = await get_search_session(parts[1])
    if not session:
        return await query.answer(
            "This suggestion expired.",
            show_alert=True,
        )

    if int(session.get("user_id", 0)) != query.from_user.id:
        return await query.answer(
            "This search belongs to another user.",
            show_alert=True,
        )

    options = session.get("spell_options") or []
    index = int(parts[2])
    if index >= len(options):
        return await query.answer("Invalid suggestion.", show_alert=True)

    search_text = options[index]
    await query.answer("Searching…")
    await query.message.edit_text("<b>🔍 Searching…</b>")

    files, next_offset, total = await get_search_results(
        search_text,
        max_results=SEARCH_PAGE_SIZE,
        offset=0,
    )
    if not files:
        return await query.message.edit_text(
            f"No files found for <code>{esc(search_text)}</code>."
        )

    buttons = await build_file_buttons(files, True)
    new_session = await create_search_session(
        user_id=query.from_user.id,
        chat_id=query.message.chat.id,
        query=search_text,
    )

    total_pages = max(1, math.ceil(total / SEARCH_PAGE_SIZE))
    navigation = [
        InlineKeyboardButton(
            f"1/{total_pages}",
            callback_data="noop",
        )
    ]
    if next_offset != "":
        navigation.append(
            InlineKeyboardButton(
                "Next ⏩",
                callback_data=f"ppage:{new_session}:{next_offset}",
            )
        )
    buttons.append(navigation)

    await query.message.edit_text(
        f"<b>Results for:</b> <code>{esc(search_text)}</code>",
        reply_markup=InlineKeyboardMarkup(buttons),
    )