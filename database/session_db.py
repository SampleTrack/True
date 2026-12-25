"""Short-lived server-side state: callback refs, search sessions, verify tokens.

This removes every durable value from process memory, so restarts and multiple
replicas no longer break buttons or verification links, and callback_data stays
far below Telegram's 64-byte limit.
"""

import hashlib
import logging
import secrets
from datetime import UTC, datetime, timedelta
from typing import Any

from pymongo import ASCENDING

from database.client import database
from database.index_utils import safe_index
from info import VERIFY_TOKEN_TTL_MINUTES

logger = logging.getLogger(__name__)

refs = database.callback_refs
sessions = database.search_sessions
tokens = database.verify_tokens


def _now() -> datetime:
    return datetime.now(UTC)


async def ensure_session_indexes() -> None:
    await safe_index(
        refs, [("expires_at", ASCENDING)], expireAfterSeconds=0, name="ref_ttl"
    )
    await safe_index(
        sessions, [("expires_at", ASCENDING)], expireAfterSeconds=0, name="sess_ttl"
    )
    await safe_index(
        tokens, [("expires_at", ASCENDING)], expireAfterSeconds=0, name="token_ttl"
    )
    await safe_index(
        tokens, [("token_hash", ASCENDING)], unique=True, name="token_hash_uniq"
    )


# ------------------------------------------------------------- callback refs #
async def create_file_ref(file_unique_id: str, ttl_minutes: int = 180) -> str:
    key = secrets.token_urlsafe(8)
    await refs.insert_one(
        {
            "_id": key,
            "file_unique_id": file_unique_id,
            "expires_at": _now() + timedelta(minutes=ttl_minutes),
        }
    )
    return key


async def resolve_file_ref(key: str) -> str | None:
    doc = await refs.find_one({"_id": key})
    return doc.get("file_unique_id") if doc else None


# ---------------------------------------------------------- search sessions #
async def create_search_session(
    *,
    user_id: int,
    chat_id: int,
    query: str,
    file_type: str | None = None,
    ttl_minutes: int = 60,
) -> str:
    key = secrets.token_urlsafe(8)
    await sessions.insert_one(
        {
            "_id": key,
            "user_id": int(user_id),
            "chat_id": int(chat_id),
            "query": query,
            "file_type": file_type,
            "expires_at": _now() + timedelta(minutes=ttl_minutes),
        }
    )
    return key


async def get_search_session(key: str) -> dict[str, Any] | None:
    return await sessions.find_one({"_id": key})


async def store_spell_options(
    key: str, options: list[str], ttl_minutes: int = 30
) -> None:
    await sessions.update_one(
        {"_id": key},
        {
            "$set": {
                "spell_options": options,
                "expires_at": _now() + timedelta(minutes=ttl_minutes),
            }
        },
        upsert=True,
    )


# ------------------------------------------------------------ verify tokens #
def _hash(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


async def create_verify_token(user_id: int, payload: str | None = None) -> str:
    token = secrets.token_urlsafe(24)
    await tokens.insert_one(
        {
            "token_hash": _hash(token),
            "user_id": int(user_id),
            "payload": payload,
            "used": False,
            "created_at": _now(),
            "expires_at": _now() + timedelta(minutes=VERIFY_TOKEN_TTL_MINUTES),
        }
    )
    return token


async def consume_verify_token(user_id: int, token: str) -> dict[str, Any] | None:
    """Single-use, constant-time-safe, expiry-checked token redemption."""
    return await tokens.find_one_and_update(
        {
            "token_hash": _hash(token),
            "user_id": int(user_id),
            "used": False,
            "expires_at": {"$gt": _now()},
        },
        {"$set": {"used": True, "used_at": _now()}},
    )
