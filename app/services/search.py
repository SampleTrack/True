"""Shared search UI helpers: file buttons, pagination, and spell suggestions."""

from __future__ import annotations

import logging
import math
import re

from bs4 import BeautifulSoup
from pyrogram.types import InlineKeyboardButton

from app.config import get_settings
from app.db.media import FileDoc
from app.db.sessions import create_file_refs
from app.services.formatting import button_label, get_size, normalise_query
from app.services.http import get_http_session

logger = logging.getLogger(__name__)


async def build_file_buttons(
    files: list[FileDoc],
    *,
    single_button: bool = True,
) -> list[list[InlineKeyboardButton]]:
    references = await create_file_refs([file.file_unique_id for file in files])
    rows: list[list[InlineKeyboardButton]] = []
    for file, reference in zip(files, references, strict=True):
        callback = f"file:{reference}"
        size_text = get_size(file.file_size)

        if single_button:
            rows.append(
                [
                    InlineKeyboardButton(
                        button_label(file.file_name, size_text),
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
                    InlineKeyboardButton(size_text, callback_data=callback),
                ]
            )
    return rows


def build_pagination_row(
    *,
    prefix: str,
    session_id: str,
    offset: int,
    next_offset: int | str,
    total: int,
    page_size: int | None = None,
) -> list[InlineKeyboardButton]:
    size = page_size or get_settings().search_page_size
    total_pages = max(1, math.ceil(total / size))
    current_page = offset // size + 1
    row: list[InlineKeyboardButton] = []

    if offset > 0:
        row.append(
            InlineKeyboardButton(
                "⏪ Back",
                callback_data=f"{prefix}:{session_id}:{max(0, offset - size)}",
            )
        )
    row.append(InlineKeyboardButton(f"{current_page}/{total_pages}", callback_data="noop"))
    if next_offset != "":
        row.append(
            InlineKeyboardButton(
                "Next ⏩",
                callback_data=f"{prefix}:{session_id}:{next_offset}",
            )
        )
    return row


async def search_gagala(text: str) -> list[str]:
    session = await get_http_session()
    query = re.sub(r"\s+", "+", normalise_query(text))
    if not query:
        return []
    try:
        async with session.get(
            f"https://www.google.com/search?q={query}",
            raise_for_status=True,
        ) as response:
            html = await response.text()
        soup = BeautifulSoup(html, "html.parser")
        return [tag.get_text() for tag in soup.find_all("h3")][:10]
    except Exception:
        logger.warning("Spell-check lookup failed", exc_info=True)
        return []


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
