import logging
import math
import re

from pyrogram import Client, enums, filters
from pyrogram.errors import MessageNotModified, UserIsBlocked
from pyrogram.types import InlineKeyboardButton, InlineKeyboardMarkup

from database.ia_filterdb import (
    FileDoc,
    get_file_details,
    get_search_results,
)
from database.session_db import (
    create_file_ref,
    create_search_session,
    get_search_session,
    resolve_file_ref,
    store_spell_options,
)
from database.users_chats_db import db
from info import (
    AUTH_GROUPS,
    DELETE_DELAY,
    DELETE_USER_QUERY,
    GROUP_SEARCH,
    IS_VERIFY,
    PROTECT_CONTENT,
    SEARCH_PAGE_SIZE,
    VERIFY_HOURS,
)
from Script import script
from utils import (
    SPAM_CACHE,
    bot_can_delete,
    build_verify_buttons,
    button_label,
    check_access,
    check_verification,
    default_caption,
    esc,
    get_settings,
    is_chat_admin,
    normalise_query,
    schedule_delete,
    search_gagala,
    send_file_to_user,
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


async def build_file_buttons(
    files: list[FileDoc],
    single_button: bool,
) -> list[list[InlineKeyboardButton]]:
    rows: list[list[InlineKeyboardButton]] = []

    for file in files:
        reference = await create_file_ref(file.file_unique_id)
        callback = f"file:{reference}"

        if single_button:
            rows.append(
                [
                    InlineKeyboardButton(
                        button_label(
                            file.file_name,
                            _size(file.file_size),
                        ),
                        callback_data=callback,
                    )
                ]
            )
        else:
            rows.append(
                [
                    InlineKeyboardButton(
                        button_label(file.file_name, "", 42).strip(),
                        callback_data=callback,
                    ),
                    InlineKeyboardButton(
                        _size(file.file_size),
                        callback_data=callback,
                    ),
                ]
            )

    return rows


def _size(value: int) -> str:
    from utils import get_size

    return get_size(value)


async def render_group_results(
    client,
    source_message,
    query_text: str,
    *,
    status_message=None,
    offset: int = 0,
    session_id: str | None = None,
):
    settings = await get_settings(source_message.chat.id)

    if status_message is None:
        status_message = await source_message.reply_text("<b>🔍 Searching…</b>")

    files, next_offset, total = await get_search_results(
        query_text,
        max_results=SEARCH_PAGE_SIZE,
        offset=offset,
    )

    if not files:
        if offset:
            await status_message.edit_text("No more files were found.")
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
            f"No files found for <code>{esc(query_text)}</code>."
        )
        if DELETE_DELAY:
            await schedule_delete(status_message, min(60, DELETE_DELAY))
        return

    buttons = await build_file_buttons(
        files,
        bool(settings.get("button", True)),
    )

    if not session_id:
        session_id = await create_search_session(
            user_id=source_message.from_user.id,
            chat_id=source_message.chat.id,
            query=query_text,
        )

    total_pages = max(1, math.ceil(total / SEARCH_PAGE_SIZE))
    current_page = offset // SEARCH_PAGE_SIZE + 1
    navigation: list[InlineKeyboardButton] = []

    if offset > 0:
        navigation.append(
            InlineKeyboardButton(
                "⏪ Back",
                callback_data=f"gpage:{session_id}:{max(0, offset - SEARCH_PAGE_SIZE)}",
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
                callback_data=f"gpage:{session_id}:{next_offset}",
            )
        )

    buttons.append(navigation)

    await status_message.edit_text(
        f"<b>Results for:</b> <code>{esc(query_text)}</code>\n"
        f"Found: <code>{total}</code>",
        reply_markup=InlineKeyboardMarkup(buttons),
    )

    if DELETE_DELAY:
        await schedule_delete(status_message, DELETE_DELAY)
    if DELETE_USER_QUERY and await bot_can_delete(client, source_message.chat.id):
        await schedule_delete(source_message, DELETE_DELAY)


async def find_spell_suggestions(query_text: str) -> list[str]:
    results = await search_gagala(f"{query_text} movie")
    cleaned: list[str] = []

    for result in results:
        value = re.sub(
            r"(?i)\b(imdb|wikipedia|reviews?|full movie|film|series)\b",
            "",
            result,
        )
        value = re.sub(r"\s+", " ", value).strip(" -|()")
        if value and value.lower() != query_text.lower() and value not in cleaned:
            cleaned.append(value)
        if len(cleaned) == 3:
            break

    return cleaned


@Client.on_message(
    filters.group & filters.incoming & (filters.forwarded | filters.media),
    group=-1,
)
async def group_moderation_handler(client, message):
    if not message.from_user:
        return

    if AUTH_GROUPS and message.chat.id not in AUTH_GROUPS:
        return

    settings = await get_settings(message.chat.id)
    is_forwarded = bool(
        message.forward_date or message.forward_from or message.forward_from_chat
    )
    should_delete = (is_forwarded and settings.get("delete_forwards", False)) or (
        bool(message.media) and settings.get("delete_media", False)
    )
    if not should_delete:
        return

    if await is_chat_admin(client, message.chat.id, message.from_user.id):
        return

    if await bot_can_delete(client, message.chat.id):
        await schedule_delete(message)
        message.stop_propagation()


@Client.on_message(
    filters.group & filters.incoming & filters.text & ~filters.regex(r"^[!/.,]")
)
async def group_search_handler(client, message):
    if not GROUP_SEARCH or not message.from_user:
        return

    if AUTH_GROUPS and message.chat.id not in AUTH_GROUPS:
        return

    user_id = message.from_user.id
    allowed, reason = await check_access(
        client,
        user_id,
        require_subscription=False,
    )
    if not allowed:
        if reason == "maintenance":
            reply = await message.reply_text("🛠 The bot is under maintenance.")
            if DELETE_DELAY:
                await schedule_delete(reply, min(60, DELETE_DELAY))
        return

    await db.upsert_user(
        user_id,
        message.from_user.first_name or message.from_user.username,
    )
    await db.upsert_chat(
        message.chat.id,
        message.chat.title,
        message.chat.username,
    )

    text = normalise_query(message.text)
    if len(text) < 2 or text.casefold() in IGNORE_TEXTS:
        return

    settings = await get_settings(message.chat.id)
    user_is_admin = await is_chat_admin(
        client,
        message.chat.id,
        user_id,
    )

    if not user_is_admin:
        if URL_RE.search(text):
            if settings.get("delete_links", True) and await bot_can_delete(
                client, message.chat.id
            ):
                await schedule_delete(message)
            return

        spam_key = (message.chat.id, user_id)
        previous = SPAM_CACHE.get(spam_key)
        if previous and previous["text"] == text.casefold():
            count = int(previous["count"]) + 1
        else:
            count = 1

        SPAM_CACHE[spam_key] = {
            "text": text.casefold(),
            "count": count,
        }

        if count >= 3:
            if await bot_can_delete(client, message.chat.id):
                await schedule_delete(message)
            return

    await render_group_results(client, message, text)


@Client.on_callback_query(filters.regex(r"^gpage:"))
async def group_pagination(client, query):
    parts = query.data.split(":", 2)
    if len(parts) != 3 or not parts[2].isdigit():
        return await query.answer("Invalid page button.", show_alert=True)

    session_id = parts[1]
    offset = int(parts[2])
    session = await get_search_session(session_id)

    if not session:
        return await query.answer(
            "This search session expired. Search again.",
            show_alert=True,
        )

    if int(session.get("user_id", 0)) != query.from_user.id:
        return await query.answer(
            "This search belongs to another user.",
            show_alert=True,
        )

    files, next_offset, total = await get_search_results(
        session["query"],
        file_type=session.get("file_type"),
        max_results=SEARCH_PAGE_SIZE,
        offset=offset,
    )
    if not files:
        return await query.answer("No more files found.", show_alert=True)

    settings = await get_settings(query.message.chat.id)
    buttons = await build_file_buttons(
        files,
        bool(settings.get("button", True)),
    )

    total_pages = max(1, math.ceil(total / SEARCH_PAGE_SIZE))
    current_page = offset // SEARCH_PAGE_SIZE + 1
    navigation: list[InlineKeyboardButton] = []

    if offset > 0:
        navigation.append(
            InlineKeyboardButton(
                "⏪ Back",
                callback_data=f"gpage:{session_id}:{max(0, offset - SEARCH_PAGE_SIZE)}",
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
                callback_data=f"gpage:{session_id}:{next_offset}",
            )
        )

    buttons.append(navigation)

    try:
        await query.message.edit_reply_markup(InlineKeyboardMarkup(buttons))
    except MessageNotModified:
        pass
    await query.answer()


@Client.on_callback_query(filters.regex(r"^gspell:"))
async def group_spell_callback(client, query):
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

    settings = await get_settings(query.message.chat.id)
    buttons = await build_file_buttons(
        files,
        bool(settings.get("button", True)),
    )
    new_session = await create_search_session(
        user_id=query.from_user.id,
        chat_id=query.message.chat.id,
        query=search_text,
    )

    total_pages = max(1, math.ceil(total / SEARCH_PAGE_SIZE))
    navigation = [InlineKeyboardButton("1/" + str(total_pages), callback_data="noop")]
    if next_offset != "":
        navigation.append(
            InlineKeyboardButton(
                "Next ⏩",
                callback_data=f"gpage:{new_session}:{next_offset}",
            )
        )
    buttons.append(navigation)

    await query.message.edit_text(
        f"<b>Results for:</b> <code>{esc(search_text)}</code>",
        reply_markup=InlineKeyboardMarkup(buttons),
    )


@Client.on_callback_query(filters.regex(r"^file:"))
async def file_delivery_callback(client, query):
    reference = query.data.split(":", 1)[1]
    user_id = query.from_user.id

    allowed, reason = await check_access(
        client,
        user_id,
        require_subscription=True,
    )
    if not allowed:
        messages = {
            "banned": "You are banned from this bot.",
            "maintenance": "The bot is under maintenance.",
            "not_authorised": "You are not authorised.",
            "subscribe": "Join the required channel and try again.",
        }
        return await query.answer(
            messages.get(reason, "Access denied."),
            show_alert=True,
        )

    file_unique_id = await resolve_file_ref(reference)
    if not file_unique_id:
        return await query.answer(
            "This file button expired. Search again.",
            show_alert=True,
        )

    file = await get_file_details(file_unique_id)
    if not file:
        return await query.answer(
            "This file no longer exists.",
            show_alert=True,
        )

    if IS_VERIFY and not await check_verification(user_id):
        buttons = await build_verify_buttons(user_id, reference)
        try:
            await client.send_message(
                user_id,
                script.VERIFY_MSG.format(
                    mention=query.from_user.mention,
                    hours=VERIFY_HOURS,
                ),
                reply_markup=InlineKeyboardMarkup(buttons),
            )
        except UserIsBlocked:
            return await query.answer(
                "Start and unblock the bot in private chat first.",
                show_alert=True,
            )
        except Exception:
            logger.exception("Could not send verification prompt")
            return await query.answer(
                "Open the bot in private chat first.",
                show_alert=True,
            )

        return await query.answer(
            "Verification required. Check your private chat.",
            show_alert=True,
        )

    protect = PROTECT_CONTENT
    if query.message and query.message.chat.type in (
        enums.ChatType.GROUP,
        enums.ChatType.SUPERGROUP,
    ):
        settings = await get_settings(query.message.chat.id)
        protect = bool(settings.get("file_secure", PROTECT_CONTENT))

    try:
        sent = await send_file_to_user(
            client,
            user_id,
            file,
            protect=protect,
            caption=default_caption(file),
        )
        if DELETE_DELAY:
            await schedule_delete(sent, DELETE_DELAY)
        await query.answer("File sent in private chat.", show_alert=True)
    except UserIsBlocked:
        await query.answer(
            "Start and unblock the bot in private chat first.",
            show_alert=True,
        )
    except Exception:
        logger.exception(
            "Delivery failed: user=%s file=%s",
            user_id,
            file_unique_id,
        )
        await query.answer(
            "Delivery failed. The stored file may be stale.",
            show_alert=True,
        )


@Client.on_callback_query(filters.regex(r"^(noop|close_result)$"))
async def passive_callbacks(client, query):
    if query.data == "close_result":
        await schedule_delete(query.message)
    else:
        await query.answer()
