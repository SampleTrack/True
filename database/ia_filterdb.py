"""Media index.

Changes vs the old version:
  * plain Motor documents (no umongo/marshmallow)
  * `_id` is `file_unique_id` (stable) instead of `file_id` (rotates)
  * source chat/message stored so an expired file reference can be refreshed
  * every search term is re.escape()d, length-capped and token-joined
  * result counting is capped (MAX_SEARCH_COUNT) instead of counting forever
"""

import logging
import re
import unicodedata
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any

from pymongo import ASCENDING, TEXT
from pymongo.errors import DuplicateKeyError, OperationFailure

from database.client import database
from database.index_utils import safe_index
from info import (
    COLLECTION_NAME,
    MAX_QUERY_LENGTH,
    MAX_SEARCH_COUNT,
    SEARCH_PAGE_SIZE,
    USE_CAPTION_FILTER,
)

logger = logging.getLogger(__name__)

collection = database[COLLECTION_NAME]

SAVED = "saved"
DUPLICATE = "duplicate"
ERROR = "error"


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
    def from_mongo(cls, raw: dict[str, Any]) -> "FileDoc":
        return cls(
            file_unique_id=raw["_id"],
            file_id=raw.get("file_id", ""),
            file_name=raw.get("file_name") or "Unknown",
            file_size=int(raw.get("file_size") or 0),
            file_type=raw.get("file_type"),
            mime_type=raw.get("mime_type"),
            caption=raw.get("caption"),
            source_chat_id=raw.get("source_chat_id"),
            source_message_id=raw.get("source_message_id"),
        )


async def ensure_media_indexes() -> None:
    await safe_index(collection, [("file_type", ASCENDING)], name="file_type_idx")
    await safe_index(collection, [("file_name", ASCENDING)], name="file_name_idx")
    try:
        await collection.create_index(
            [("file_name", TEXT), ("caption", TEXT)],
            weights={"file_name": 10, "caption": 2},
            name="media_text_idx",
            default_language="english",
        )
    except OperationFailure as error:
        # A different text index already exists; keep running with regex search.
        logger.warning("Text index not created: %s", error)


def normalise_query(value: str | None) -> str:
    if not value:
        return ""
    value = unicodedata.normalize("NFKC", str(value))
    value = re.sub(r"\s+", " ", value).strip()
    return value[:MAX_QUERY_LENGTH]


def build_search_regex(query: str) -> re.Pattern | None:
    """Escape every token so user input can never become a regex."""
    tokens = [re.escape(token) for token in normalise_query(query).split() if token]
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
    now = datetime.now(timezone.utc)
    clean_name = re.sub(r"[_\-.+]", " ", str(file_name or "")).strip() or "Unknown"

    try:
        result = await collection.update_one(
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
        return SAVED
    return DUPLICATE


async def refresh_file_id(file_unique_id: str, file_id: str) -> None:
    await collection.update_one(
        {"_id": file_unique_id},
        {"$set": {"file_id": file_id, "updated_at": datetime.now(timezone.utc)}},
    )


async def get_file_details(file_unique_id: str) -> FileDoc | None:
    raw = await collection.find_one({"_id": file_unique_id})
    return FileDoc.from_mongo(raw) if raw else None


async def get_search_results(
    query: str,
    file_type: str | None = None,
    max_results: int = SEARCH_PAGE_SIZE,
    offset: int = 0,
) -> tuple[list[FileDoc], int | str, int]:
    """Return (files, next_offset, total).

    `total` is capped at MAX_SEARCH_COUNT so a huge library never costs a full
    collection scan on every keystroke.
    """
    regex = build_search_regex(query)
    if regex is None:
        return [], "", 0

    if USE_CAPTION_FILTER:
        selector: dict[str, Any] = {
            "$or": [{"file_name": regex}, {"caption": regex}]
        }
    else:
        selector = {"file_name": regex}

    if file_type:
        selector = {"$and": [selector, {"file_type": file_type}]}

    try:
        total = await collection.count_documents(selector, limit=MAX_SEARCH_COUNT)
        cursor = (
            collection.find(selector)
            .sort("_id", ASCENDING)
            .skip(max(0, int(offset)))
            .limit(max_results)
        )
        rows = await cursor.to_list(length=max_results)
    except Exception:
        logger.exception("Search failed for query=%r", query)
        return [], "", 0

    files = [FileDoc.from_mongo(row) for row in rows]
    next_offset = offset + len(files)
    if len(files) < max_results or next_offset >= total:
        next_offset = ""

    return files, next_offset, total


async def count_documents() -> int:
    return await collection.estimated_document_count()


async def delete_files(query: str) -> int:
    regex = build_search_regex(query)
    if regex is None:
        return 0
    result = await collection.delete_many({"file_name": regex})
    return result.deleted_count
