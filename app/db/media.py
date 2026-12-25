"""Media index and search queries."""

from __future__ import annotations

import logging
import re
import unicodedata
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any

from cachetools import TTLCache
from pymongo import ASCENDING, TEXT
from pymongo.errors import DuplicateKeyError, OperationFailure

from app.config import get_settings
from app.db.client import get_database
from app.db.indexes import safe_index

logger = logging.getLogger(__name__)

SAVED = "saved"
DUPLICATE = "duplicate"
ERROR = "error"

_SEARCH_CACHE: TTLCache[tuple[str, str | None, int, int], tuple[list[Any], int | str, int]] = (
    TTLCache(maxsize=1_000, ttl=60)
)
_FILE_CACHE: TTLCache[str, Any] = TTLCache(maxsize=5_000, ttl=300)


def _collection():
    return get_database()[get_settings().collection_name]


@dataclass(slots=True)
class FileDoc:
    file_unique_id: str
    file_id: str
    file_name: str
    file_size: int
    file_type: str | None = None
    mime_type: str | None = None
    caption: str | None = None
    source_chat_id: int | None = None
    source_message_id: int | None = None

    @classmethod
    def from_mongo(cls, raw: dict[str, Any]) -> FileDoc:
        raw_id = str(raw["_id"])
        return cls(
            file_unique_id=raw_id,
            file_id=raw.get("file_id") or raw_id,
            file_name=raw.get("file_name") or "Unknown",
            file_size=int(raw.get("file_size") or 0),
            file_type=raw.get("file_type"),
            mime_type=raw.get("mime_type"),
            caption=raw.get("caption"),
            source_chat_id=raw.get("source_chat_id"),
            source_message_id=raw.get("source_message_id"),
        )


async def ensure_media_indexes() -> None:
    col = _collection()
    await safe_index(col, [("file_type", ASCENDING)], name="file_type_idx")
    await safe_index(col, [("file_name", ASCENDING)], name="file_name_idx")
    try:
        await col.create_index(
            [("file_name", TEXT), ("caption", TEXT)],
            weights={"file_name": 10, "caption": 2},
            name="media_text_idx",
            default_language="english",
        )
    except OperationFailure as error:
        logger.warning("Text index not created: %s", error)


def normalise_query(value: str | None, *, max_length: int = 100) -> str:
    if not value:
        return ""
    normalised = unicodedata.normalize("NFKC", str(value))
    normalised = re.sub(r"\s+", " ", normalised).strip()
    return normalised[:max_length]


def build_search_regex(query: str, *, max_length: int = 100) -> re.Pattern[str] | None:
    """Escape every token so user input can never become an arbitrary regex."""
    tokens = [
        re.escape(token)
        for token in normalise_query(query, max_length=max_length).split()
        if token
    ]
    if not tokens:
        return None
    return re.compile(r".*[\s._\-+]*".join(tokens), re.IGNORECASE)


async def save_file(
    *,
    file_id: str,
    file_unique_id: str,
    file_name: str,
    file_size: int,
    file_type: str | None = None,
    mime_type: str | None = None,
    caption: str | None = None,
    source_chat_id: int | None = None,
    source_message_id: int | None = None,
) -> str:
    """Insert or refresh one media document. Returns SAVED / DUPLICATE / ERROR."""
    now = datetime.now(UTC)
    clean_name = re.sub(r"[_\-.+]", " ", str(file_name or "")).strip() or "Unknown"

    try:
        result = await _collection().update_one(
            {"_id": file_unique_id},
            {
                "$set": {
                    "file_id": file_id,
                    "file_name": clean_name,
                    "file_size": int(file_size or 0),
                    "file_type": file_type,
                    "mime_type": mime_type,
                    "caption": caption,
                    "source_chat_id": source_chat_id,
                    "source_message_id": source_message_id,
                    "updated_at": now,
                },
                "$setOnInsert": {"created_at": now},
            },
            upsert=True,
        )
    except DuplicateKeyError:
        return DUPLICATE
    except Exception:
        logger.exception("save_file failed for %s", file_unique_id)
        return ERROR

    if result.upserted_id is not None:
        _SEARCH_CACHE.clear()
        _FILE_CACHE.pop(file_unique_id, None)
        return SAVED
    _FILE_CACHE.pop(file_unique_id, None)
    return DUPLICATE


async def refresh_file_id(file_unique_id: str, file_id: str) -> None:
    _FILE_CACHE.pop(file_unique_id, None)
    await _collection().update_one(
        {"_id": file_unique_id},
        {"$set": {"file_id": file_id, "updated_at": datetime.now(UTC)}},
    )


async def get_file_details(file_unique_id: str) -> FileDoc | None:
    cached = _FILE_CACHE.get(file_unique_id)
    if cached is not None:
        return cached
    raw = await _collection().find_one({"_id": file_unique_id})
    if not raw:
        return None
    doc = FileDoc.from_mongo(raw)
    _FILE_CACHE[file_unique_id] = doc
    return doc


async def get_search_results(
    query: str,
    file_type: str | None = None,
    max_results: int | None = None,
    offset: int = 0,
) -> tuple[list[FileDoc], int | str, int]:
    """Return (files, next_offset, total), capped at settings.max_search_count."""
    settings = get_settings()
    page_size = max_results or settings.search_page_size
    norm = normalise_query(query, max_length=settings.max_query_length)
    if not norm:
        return [], "", 0

    cache_key = (norm.casefold(), file_type, page_size, max(0, int(offset)))
    cached = _SEARCH_CACHE.get(cache_key)
    if cached is not None:
        return cached

    regex = build_search_regex(norm, max_length=settings.max_query_length)
    if regex is None:
        return [], "", 0

    if settings.use_caption_filter:
        selector: dict[str, Any] = {"$or": [{"file_name": regex}, {"caption": regex}]}
    else:
        selector = {"file_name": regex}

    if file_type:
        selector = {"$and": [selector, {"file_type": file_type}]}

    import asyncio

    col = _collection()
    try:
        cursor = (
            col.find(selector)
            .sort("_id", ASCENDING)
            .skip(max(0, int(offset)))
            .limit(page_size)
        )
        rows, total = await asyncio.gather(
            cursor.to_list(length=page_size),
            col.count_documents(selector, limit=settings.max_search_count),
        )
    except Exception:
        logger.exception("Search failed for query=%r", query)
        return [], "", 0

    files = [FileDoc.from_mongo(row) for row in rows]
    for f in files:
        _FILE_CACHE[f.file_unique_id] = f

    next_offset: int | str = offset + len(files)
    if len(files) < page_size or next_offset >= total:
        next_offset = ""

    result = (files, next_offset, total)
    _SEARCH_CACHE[cache_key] = result
    return result


async def count_documents() -> int:
    return await _collection().estimated_document_count()


async def delete_files(query: str) -> int:
    settings = get_settings()
    regex = build_search_regex(query, max_length=settings.max_query_length)
    if regex is None:
        return 0
    result = await _collection().delete_many({"file_name": regex})
    if result.deleted_count:
        _SEARCH_CACHE.clear()
        _FILE_CACHE.clear()
    return result.deleted_count
