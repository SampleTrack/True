"""Users, groups, bans, settings, verification and statistics.

All datetimes are stored in UTC. Display conversion happens in utils.py.
"""

import logging
from datetime import UTC, datetime, timedelta
from typing import Any

from pymongo import ASCENDING
from pymongo.errors import DuplicateKeyError

from database.client import database
from info import (
    DELETE_DELAY,
    MELCOW_NEW_USERS,
    PROTECT_CONTENT,
    SINGLE_BUTTON,
    SPELL_CHECK_REPLY,
)

logger = logging.getLogger(__name__)

DEFAULT_SETTINGS: dict[str, Any] = {
    "button": SINGLE_BUTTON,
    "file_secure": PROTECT_CONTENT,
    "spell_check": SPELL_CHECK_REPLY,
    "welcome": MELCOW_NEW_USERS,
    "auto_delete": bool(DELETE_DELAY),
    "delete_links": True,
    "delete_forwards": False,
    "delete_media": False,
}


def utcnow() -> datetime:
    return datetime.now(UTC)


class Database:
    def __init__(self) -> None:
        self.db = database
        self.col = database.users
        self.grp = database.groups
        self.meta = database.bot_meta

    # ---------------------------------------------------------------- setup #
    async def _dedupe_by_id(self, collection, label: str) -> int:
        """Remove duplicate documents sharing the same `id`, keeping the oldest.

        Needed so the unique index can be built on data created before the
        index existed.
        """
        pipeline = [
            {"$match": {"id": {"$exists": True}}},
            {"$sort": {"_id": 1}},
            {"$group": {"_id": "$id", "ids": {"$push": "$_id"}, "count": {"$sum": 1}}},
            {"$match": {"count": {"$gt": 1}}},
        ]
        removed = 0
        async for doc in collection.aggregate(pipeline, allowDiskUse=True):
            extra = doc["ids"][1:]  # keep the oldest, drop the rest
            result = await collection.delete_many({"_id": {"$in": extra}})
            removed += result.deleted_count
        if removed:
            logger.warning("Removed %d duplicate documents from %s", removed, label)
        return removed

    async def ensure_indexes(self) -> None:
        await self._dedupe_by_id(self.col, "users")
        await self._dedupe_by_id(self.grp, "groups")

        await self.col.create_index(
            [("id", ASCENDING)], unique=True, name="user_id_uniq"
        )
        await self.col.create_index(
            [("created_at", ASCENDING)], name="user_created_idx"
        )
        await self.grp.create_index(
            [("id", ASCENDING)], unique=True, name="chat_id_uniq"
        )
        await self.grp.create_index(
            [("created_at", ASCENDING)], name="chat_created_idx"
        )

    # ---------------------------------------------------------------- users #
    async def upsert_user(self, user_id: int, name: str | None) -> bool:
        """Create or update a user atomically. Returns True when newly created."""
        now = utcnow()
        result = await self.col.update_one(
            {"id": int(user_id)},
            {
                "$set": {"name": name or "User", "last_active": now},
                "$setOnInsert": {
                    "id": int(user_id),
                    "created_at": now,
                    "ban_status": {"is_banned": False, "ban_reason": ""},
                    "verified_until": None,
                },
            },
            upsert=True,
        )
        return result.upserted_id is not None

    async def is_user_exist(self, user_id: int) -> bool:
        return await self.col.count_documents({"id": int(user_id)}, limit=1) == 1

    async def total_users_count(self) -> int:
        return await self.col.count_documents({})

    async def daily_users_count(self, start: datetime, end: datetime) -> int:
        return await self.col.count_documents(
            {"created_at": {"$gte": start, "$lt": end}}
        )

    def get_all_users(self):
        return self.col.find({}, {"id": 1, "name": 1, "ban_status": 1}).sort(
            "_id", ASCENDING
        )

    async def delete_user(self, user_id: int) -> None:
        await self.col.delete_one({"id": int(user_id)})

    # ----------------------------------------------------------------- bans #
    async def ban_user(self, user_id: int, reason: str = "No reason provided") -> bool:
        result = await self.col.update_one(
            {"id": int(user_id)},
            {"$set": {"ban_status": {"is_banned": True, "ban_reason": reason}}},
            upsert=True,
        )
        return result.matched_count > 0 or result.upserted_id is not None

    async def remove_ban(self, user_id: int) -> bool:
        result = await self.col.update_one(
            {"id": int(user_id)},
            {"$set": {"ban_status": {"is_banned": False, "ban_reason": ""}}},
        )
        return result.matched_count > 0

    async def get_ban_status(self, user_id: int) -> dict[str, Any]:
        user = await self.col.find_one({"id": int(user_id)}, {"ban_status": 1})
        if not user:
            return {"is_banned": False, "ban_reason": ""}
        status = user.get("ban_status") or {}
        return {
            "is_banned": bool(status.get("is_banned", False)),
            "ban_reason": status.get("ban_reason", ""),
        }

    async def get_banned(self) -> tuple[set[int], set[int]]:
        users = {
            doc["id"]
            async for doc in self.col.find({"ban_status.is_banned": True}, {"id": 1})
        }
        chats = {
            doc["id"]
            async for doc in self.grp.find({"chat_status.is_disabled": True}, {"id": 1})
        }
        return users, chats

    # ---------------------------------------------------------- verification #
    async def set_verified(self, user_id: int, until: datetime) -> None:
        await self.col.update_one(
            {"id": int(user_id)},
            {"$set": {"verified_until": until, "verified_at": utcnow()}},
            upsert=True,
        )

    async def is_verified(self, user_id: int) -> bool:
        user = await self.col.find_one({"id": int(user_id)}, {"verified_until": 1})
        if not user:
            return False
        until = user.get("verified_until")
        return bool(until and until > utcnow())

    async def verified_until(self, user_id: int) -> datetime | None:
        user = await self.col.find_one({"id": int(user_id)}, {"verified_until": 1})
        return user.get("verified_until") if user else None

    # ---------------------------------------------------------------- chats #
    async def upsert_chat(
        self, chat_id: int, title: str | None, username: str | None = None
    ) -> bool:
        now = utcnow()
        result = await self.grp.update_one(
            {"id": int(chat_id)},
            {
                "$set": {
                    "title": title or "",
                    "username": username,
                    "active": True,
                    "last_seen": now,
                },
                "$setOnInsert": {
                    "id": int(chat_id),
                    "created_at": now,
                    "chat_status": {"is_disabled": False, "reason": ""},
                    "settings": dict(DEFAULT_SETTINGS),
                },
            },
            upsert=True,
        )
        return result.upserted_id is not None

    async def find_chat(self, chat_id: int) -> dict[str, Any] | None:
        return await self.grp.find_one({"id": int(chat_id)})

    async def chat_exists(self, chat_id: int) -> bool:
        return await self.grp.count_documents({"id": int(chat_id)}, limit=1) == 1

    async def get_chat_status(self, chat_id: int) -> dict[str, Any]:
        chat = await self.grp.find_one({"id": int(chat_id)}, {"chat_status": 1})
        if not chat:
            return {"is_disabled": False, "reason": ""}
        status = chat.get("chat_status") or {}
        return {
            "is_disabled": bool(status.get("is_disabled", False)),
            "reason": status.get("reason", ""),
        }

    async def disable_chat(
        self, chat_id: int, reason: str = "No reason provided"
    ) -> bool:
        result = await self.grp.update_one(
            {"id": int(chat_id)},
            {"$set": {"chat_status": {"is_disabled": True, "reason": reason}}},
            upsert=True,
        )
        return result.matched_count > 0 or result.upserted_id is not None

    async def re_enable_chat(self, chat_id: int) -> bool:
        result = await self.grp.update_one(
            {"id": int(chat_id)},
            {"$set": {"chat_status": {"is_disabled": False, "reason": ""}}},
        )
        return result.matched_count > 0

    async def mark_chat_inactive(self, chat_id: int) -> None:
        await self.grp.update_one(
            {"id": int(chat_id)},
            {"$set": {"active": False, "left_at": utcnow()}},
        )

    async def total_chat_count(self) -> int:
        return await self.grp.count_documents({})

    async def daily_chats_count(self, start: datetime, end: datetime) -> int:
        return await self.grp.count_documents(
            {"created_at": {"$gte": start, "$lt": end}}
        )

    def get_all_chats(self):
        return self.grp.find({}, {"id": 1, "title": 1, "chat_status": 1}).sort(
            "_id", ASCENDING
        )

    # ------------------------------------------------------------- settings #
    async def get_settings(self, chat_id: int) -> dict[str, Any]:
        chat = await self.grp.find_one({"id": int(chat_id)}, {"settings": 1})
        settings = dict(DEFAULT_SETTINGS)
        if chat and isinstance(chat.get("settings"), dict):
            settings.update(chat["settings"])
        return settings

    async def update_settings(self, chat_id: int, settings: dict[str, Any]) -> None:
        await self.grp.update_one(
            {"id": int(chat_id)},
            {"$set": {"settings": settings}},
            upsert=True,
        )

    # ---------------------------------------------------------- maintenance #
    async def get_maintenance(self) -> bool:
        doc = await self.meta.find_one({"_id": "maintenance"})
        return bool(doc and doc.get("enabled"))

    async def set_maintenance(self, enabled: bool) -> None:
        await self.meta.update_one(
            {"_id": "maintenance"},
            {"$set": {"enabled": bool(enabled), "updated_at": utcnow()}},
            upsert=True,
        )

    # ------------------------------------------------------------ reporting #
    async def claim_daily_report(self, report_date: str) -> bool:
        """Only one instance/restart may send the report for a given date."""
        try:
            result = await self.meta.update_one(
                {"_id": "daily_report", "last_sent_date": {"$ne": report_date}},
                {"$set": {"last_sent_date": report_date, "sent_at": utcnow()}},
                upsert=True,
            )
        except DuplicateKeyError:
            # Doc exists and already has this date -> someone else claimed it.
            return False
        return result.modified_count > 0 or result.upserted_id is not None

    async def acquire_lock(self, name: str, owner: str, minutes: int = 5) -> bool:
        now = utcnow()
        try:
            result = await self.meta.update_one(
                {
                    "_id": f"lock:{name}",
                    "$or": [{"expires_at": {"$lt": now}}, {"owner": owner}],
                },
                {
                    "$set": {
                        "owner": owner,
                        "expires_at": now + timedelta(minutes=minutes),
                    }
                },
                upsert=True,
            )
        except DuplicateKeyError:
            # Lock exists, not expired, held by someone else.
            return False
        return result.matched_count > 0 or result.upserted_id is not None

    async def release_lock(self, name: str, owner: str) -> None:
        await self.meta.delete_one({"_id": f"lock:{name}", "owner": owner})

    async def get_db_size(self) -> int:
        stats = await self.db.command("dbstats")
        return int(stats.get("dataSize", 0))


db = Database()
