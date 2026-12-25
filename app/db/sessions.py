"""Short-lived server-side state: callback refs, search sessions, verify tokens."""

from __future__ import annotations

import hashlib
import secrets
from datetime import UTC, datetime, timedelta
from typing import Any

from cachetools import TTLCache
from pymongo import ASCENDING

from app.config import get_settings
from app.db.client import get_database
from app.db.indexes import safe_index

_REF_CACHE: TTLCache[str, str] = TTLCache(maxsize=20_000, ttl=10_800)
_SESSION_CACHE: TTLCache[str, dict[str, Any]] = TTLCache(maxsize=10_000, ttl=3_600)


def _refs():
    return get_database().callback_refs


def _sessions():
    return get_database().search_sessions


def _tokens():
    return get_database().verify_tokens


def _now() -> datetime:
    return datetime.now(UTC)


async def ensure_session_indexes() -> None:
    await safe_index(
        _refs(), [("expires_at", ASCENDING)], expireAfterSeconds=0, name="ref_ttl"
    )
    await safe_index(
        _sessions(), [("expires_at", ASCENDING)], expireAfterSeconds=0, name="sess_ttl"
    )
    await safe_index(
        _tokens(), [("expires_at", ASCENDING)], expireAfterSeconds=0, name="token_ttl"
    )
    await safe_index(
        _tokens(), [("token_hash", ASCENDING)], unique=True, name="token_hash_uniq"
    )


async def create_file_ref(file_unique_id: str, ttl_minutes: int = 180) -> str:
    key = secrets.token_urlsafe(8)
    _REF_CACHE[key] = file_unique_id
    await _refs().insert_one(
        {
            "_id": key,
            "file_unique_id": file_unique_id,
            "expires_at": _now() + timedelta(minutes=ttl_minutes),
        }
    )
    return key


async def create_file_refs(file_unique_ids: list[str], ttl_minutes: int = 180) -> list[str]:
    if not file_unique_ids:
        return []
    expires_at = _now() + timedelta(minutes=ttl_minutes)
    keys = [secrets.token_urlsafe(8) for _ in file_unique_ids]
    docs = []
    for key, uid in zip(keys, file_unique_ids, strict=True):
        _REF_CACHE[key] = uid
        docs.append({"_id": key, "file_unique_id": uid, "expires_at": expires_at})
    await _refs().insert_many(docs, ordered=False)
    return keys


async def resolve_file_ref(key: str) -> str | None:
    cached = _REF_CACHE.get(key)
    if cached is not None:
        return cached
    doc = await _refs().find_one({"_id": key})
    if not doc:
        return None
    uid = doc.get("file_unique_id")
    if uid:
        _REF_CACHE[key] = uid
    return uid


async def create_search_session(
    *,
    user_id: int,
    chat_id: int,
    query: str,
    file_type: str | None = None,
    ttl_minutes: int = 60,
) -> str:
    key = secrets.token_urlsafe(8)
    doc = {
        "_id": key,
        "user_id": int(user_id),
        "chat_id": int(chat_id),
        "query": query,
        "file_type": file_type,
        "expires_at": _now() + timedelta(minutes=ttl_minutes),
    }
    _SESSION_CACHE[key] = doc
    await _sessions().insert_one(doc)
    return key


async def get_search_session(key: str) -> dict[str, Any] | None:
    cached = _SESSION_CACHE.get(key)
    if cached is not None:
        return cached
    doc = await _sessions().find_one({"_id": key})
    if doc:
        _SESSION_CACHE[key] = doc
    return doc


async def store_spell_options(key: str, options: list[str], ttl_minutes: int = 30) -> None:
    cached = _SESSION_CACHE.get(key)
    if cached is not None:
        cached["spell_options"] = options
    await _sessions().update_one(
        {"_id": key},
        {
            "$set": {
                "spell_options": options,
                "expires_at": _now() + timedelta(minutes=ttl_minutes),
            }
        },
        upsert=True,
    )


def _hash(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


async def create_verify_token(user_id: int, payload: str | None = None) -> str:
    token = secrets.token_urlsafe(24)
    ttl = get_settings().verify_token_ttl_minutes
    await _tokens().insert_one(
        {
            "token_hash": _hash(token),
            "user_id": int(user_id),
            "payload": payload,
            "used": False,
            "created_at": _now(),
            "expires_at": _now() + timedelta(minutes=ttl),
        }
    )
    return token


async def consume_verify_token(user_id: int, token: str) -> dict[str, Any] | None:
    """Single-use, expiry-checked token redemption."""
    now = _now()
    return await _tokens().find_one_and_update(
        {
            "token_hash": _hash(token),
            "user_id": int(user_id),
            "used": False,
            "expires_at": {"$gt": now},
        },
        {"$set": {"used": True, "used_at": now}},
    )
