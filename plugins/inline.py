import hashlib
import logging

from pyrogram import Client
from pyrogram.errors import QueryIdInvalid
from pyrogram.types import (
    InlineKeyboardButton,
    InlineKeyboardMarkup,
    InlineQueryResultCachedDocument,
)

from database.ia_filterdb import get_search_results
from info import CACHE_TIME, PM_SEARCH_WHITELIST_ONLY, SEARCH_PAGE_SIZE
from utils import check_access, default_caption, get_size, normalise_query

logger = logging.getLogger(__name__)


@Client.on_inline_query()
async def inline_search(client, query):
    user_id = query.from_user.id if query.from_user else 0
    allowed, reason = await check_access(
        client,
        user_id,
        require_subscription=True,
        whitelist_only=PM_SEARCH_WHITELIST_ONLY,
    )

    if not allowed:
        messages = {
            "subscribe": "Join the required channel first",
            "maintenance": "Bot is under maintenance",
            "banned": "Access denied",
            "not_authorised": "Private search is restricted",
        }
        try:
            await query.answer(
                results=[],
                cache_time=0,
                is_personal=True,
                switch_pm_text=messages.get(reason, "Access denied"),
                switch_pm_parameter="start",
            )
        except QueryIdInvalid:
            pass
        return

    raw_query = normalise_query(query.query)
    file_type = None

    if "|" in raw_query:
        raw_query, file_type = [
            part.strip()
            for part in raw_query.split("|", 1)
        ]
        file_type = file_type.lower() or None

    if not raw_query:
        try:
            await query.answer(
                results=[],
                cache_time=0,
                is_personal=True,
                switch_pm_text="Type a movie or series name",
                switch_pm_parameter="start",
            )
        except QueryIdInvalid:
            pass
        return

    try:
        offset = max(0, int(query.offset or 0))
    except ValueError:
        offset = 0

    files, next_offset, total = await get_search_results(
        raw_query,
        file_type=file_type,
        max_results=SEARCH_PAGE_SIZE,
        offset=offset,
    )

    reply_markup = InlineKeyboardMarkup(
        [
            [
                InlineKeyboardButton(
                    "Search again",
                    switch_inline_query_current_chat=raw_query,
                )
            ]
        ]
    )

    results = []
    for file in files:
        result_id = hashlib.sha256(
            f"{file.file_unique_id}:{offset}".encode("utf-8")
        ).hexdigest()[:32]

        results.append(
            InlineQueryResultCachedDocument(
                id=result_id,
                title=file.file_name[:64],
                document_file_id=file.file_id,
                caption=default_caption(file),
                description=(
                    f"Size: {get_size(file.file_size)} | "
                    f"Type: {file.file_type or 'file'}"
                )[:256],
                reply_markup=reply_markup,
            )
        )

    try:
        await query.answer(
            results=results,
            cache_time=min(CACHE_TIME, 15),
            is_personal=True,
            switch_pm_text=(
                f"Results: {total}"
                if results
                else f'No results for "{raw_query}"'
            ),
            switch_pm_parameter="start",
            next_offset=str(next_offset) if next_offset != "" else "",
        )
    except QueryIdInvalid:
        pass
    except Exception:
        logger.exception("Inline query failed")