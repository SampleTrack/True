import logging
import time as _time
from datetime import datetime, timedelta
import motor.motor_asyncio
import pytz
from pymongo.errors import OperationFailure
from info import (
    DATABASE_NAME,
    DATABASE_URI,
    AUTO_DELETE,
    IS_VERIFY,
    PM_FILTER_ON,
    P_TTI_SHOW_OFF,
    SINGLE_BUTTON,
    SPELL_CHECK_REPLY,
    PROTECT_CONTENT,
    USE_CAPTION_FILTER,
)

logger = logging.getLogger(__name__)
IST = pytz.timezone('Asia/Kolkata')
ACTIVITY_CACHE_TTL = 300  # 5 minutes in seconds

DEFAULT_BOT_SETTINGS = {
    'IS_VERIFY': IS_VERIFY,
    'PM_FILTER_ON': PM_FILTER_ON,
    'USE_CAPTION_FILTER': USE_CAPTION_FILTER,
    'PROTECT_CONTENT': PROTECT_CONTENT,
    'SINGLE_BUTTON': SINGLE_BUTTON,
    'SPELL_CHECK_REPLY': SPELL_CHECK_REPLY,
    'AUTO_DELETE': AUTO_DELETE,
    'P_TTI_SHOW_OFF': P_TTI_SHOW_OFF,
    'GROUP_AUTO_CLEAN': True,
    'MAINTENANCE_MODE': False,
    'AUTO_PROMO': False,
    'NEW_FILE_NOTIFY': False,
    'INLINE_PUBLIC': True,
    'DELETE_DELAY_MIN': 10,
    'PROMO_INTERVAL_HOURS': 4,
    'NOTIFY_USERS_LIMIT': 5,
    'NOTIFY_GROUPS_LIMIT': 3,
}

# Shared MongoDB client across users_chats_db and ia_filterdb
mongo_client = motor.motor_asyncio.AsyncIOMotorClient(DATABASE_URI)


def ist_now() -> datetime:
    return datetime.now(IST)


class Database:

    def __init__(self, client, database_name):
        self._client = client
        self.db = self._client[database_name]
        self.col = self.db.users
        self.grp = self.db.groups
        self.bot_cfg = self.db.bot_settings
        self._last_seen = {}

    async def _ensure_collection_indexes(self, col, specs):
        existing_info = await col.index_information()
        existing_prefixes = {
            tuple(info.get("key", ()))[:1]
            for info in existing_info.values()
            if info.get("key")
        }
        for field, kwargs in specs:
            if ((field, 1),) in existing_prefixes:
                continue
            try:
                await col.create_index(field, **kwargs)
            except OperationFailure as e:
                if e.code in (85, 86, 11000):
                    logger.warning(f"Skipping index creation on {col.name}.{field}: {e}")
                else:
                    raise

    async def ensure_indexes(self):
        """Create indexes to avoid full collection scans."""
        await self._ensure_collection_indexes(self.col, [
            ("id", {"unique": True}),
            ("timestamp", {}),
            ("last_active", {}),
            ("ban_status.is_banned", {}),
        ])
        await self._ensure_collection_indexes(self.grp, [
            ("id", {"unique": True}),
            ("timestamp", {}),
            ("chat_status.is_disabled", {}),
        ])

    def new_group(self, id, title):
        return dict(
            id=int(id),
            title=title,
            chat_status=dict(is_disabled=False, reason=""),
            timestamp=ist_now(),
        )

    async def track_user_activity(self, id, name):
        """Track or update user activity timestamp with in-memory throttling."""
        uid = int(id)
        now_mono = _time.monotonic()
        last = self._last_seen.get(uid)
        if last is not None and (now_mono - last) < ACTIVITY_CACHE_TTL:
            return
        # Cap cache size to prevent unbounded memory growth
        if len(self._last_seen) > 10000:
            cutoff = now_mono - ACTIVITY_CACHE_TTL
            self._last_seen = {k: v for k, v in self._last_seen.items() if v > cutoff}
        self._last_seen[uid] = now_mono

        now = ist_now()
        await self.col.update_one(
            {"id": uid},
            {
                "$set": {"last_active": now},
                "$setOnInsert": {
                    "id": uid,
                    "name": name,
                    "ban_status": {"is_banned": False, "ban_reason": ""},
                    "timestamp": now,
                },
            },
            upsert=True,
        )

    async def get_bot_status(self):
        """Get total users, active users, and active user percentage."""
        today = ist_now().date()
        today_start = IST.localize(datetime.combine(today, datetime.min.time()))
        today_end = today_start + timedelta(days=1)

        total_users = await self.col.count_documents({})
        daily_active_users = await self.col.count_documents({
            "last_active": {"$gte": today_start, "$lt": today_end}
        })
        active_user_percentage = (daily_active_users / total_users * 100) if total_users > 0 else 0

        return {
            "total_users": total_users,
            "daily_active_users": daily_active_users,
            "active_user_percentage": active_user_percentage,
        }

    async def daily_users_count(self, today):
        start = IST.localize(datetime.combine(today, datetime.min.time()))
        end = start + timedelta(days=1)
        return await self.col.count_documents({'timestamp': {'$gte': start, '$lt': end}})

    async def daily_chats_count(self, today):
        start = IST.localize(datetime.combine(today, datetime.min.time()))
        end = start + timedelta(days=1)
        return await self.grp.count_documents({'timestamp': {'$gte': start, '$lt': end}})

    async def update_verification(self, id, date, time):
        status = {'date': str(date), 'time': str(time)}
        await self.col.update_one({'id': int(id)}, {'$set': {'verification_status': status}}, upsert=True)

    async def get_verified(self, id):
        default = {'date': "1999-12-31", 'time': "23:59:59"}
        user = await self.col.find_one({'id': int(id)}, {'verification_status': 1})
        if user:
            return user.get("verification_status", default)
        return default

    async def add_user(self, id, name):
        uid = int(id)
        now = ist_now()
        await self.col.update_one(
            {'id': uid},
            {
                '$setOnInsert': {
                    'id': uid,
                    'name': name,
                    'ban_status': {'is_banned': False, 'ban_reason': ''},
                    'timestamp': now,
                    'last_active': now,
                }
            },
            upsert=True,
        )

    async def is_user_exist(self, id):
        user = await self.col.find_one({'id': int(id)}, {'_id': 1})
        return bool(user)

    async def total_users_count(self):
        return await self.col.count_documents({})

    async def remove_ban(self, id):
        ban_status = dict(is_banned=False, ban_reason='')
        await self.col.update_one({'id': int(id)}, {'$set': {'ban_status': ban_status}})

    async def ban_user(self, user_id, ban_reason="No Reason"):
        ban_status = dict(is_banned=True, ban_reason=ban_reason)
        await self.col.update_one({'id': int(user_id)}, {'$set': {'ban_status': ban_status}})

    async def get_ban_status(self, id):
        default = dict(is_banned=False, ban_reason='')
        user = await self.col.find_one({'id': int(id)}, {'ban_status': 1})
        if not user:
            return default
        return user.get('ban_status', default)

    async def get_all_users(self):
        return self.col.find({})

    async def get_banned(self):
        users = self.col.find({'ban_status.is_banned': True}, {'id': 1})
        chats = self.grp.find({'chat_status.is_disabled': True}, {'id': 1})
        b_chats = {chat['id'] async for chat in chats}
        b_users = {user['id'] async for user in users}
        return b_users, b_chats

    async def is_chat_exist(self, chat):
        doc = await self.grp.find_one({'id': int(chat)}, {'_id': 1})
        return bool(doc)

    async def add_chat(self, chat, title, username=None):
        cid = int(chat)
        chat_doc = self.new_group(cid, title)
        if username:
            chat_doc['username'] = username
        await self.grp.update_one(
            {'id': cid},
            {'$setOnInsert': chat_doc},
            upsert=True,
        )

    async def get_chat(self, chat):
        doc = await self.grp.find_one({'id': int(chat)}, {'chat_status': 1})
        return False if not doc else doc.get('chat_status', {'is_disabled': False, 'reason': ''})

    async def total_chat_count(self):
        return await self.grp.count_documents({})

    async def re_enable_chat(self, id):
        chat_status = dict(is_disabled=False, reason="")
        await self.grp.update_one({'id': int(id)}, {'$set': {'chat_status': chat_status}})

    async def save_pending_token(self, id: int, token: str):
        """Persist verification token on user doc (max 3 recent) so Render restarts keep links valid."""
        now = ist_now()
        await self.col.update_one(
            {'id': int(id)},
            {'$push': {'pending_tokens': {'$each': [{'t': token, 'ts': now}], '$slice': -3}}},
            upsert=True,
        )

    async def consume_pending_token(self, id: int, token: str, max_age_hours: int = 12) -> bool:
        """Validate and atomically consume a persisted verification token."""
        doc = await self.col.find_one({'id': int(id)}, {'pending_tokens': 1})
        if not doc:
            return False
        cutoff = datetime.utcnow() - timedelta(hours=max_age_hours)
        valid = False
        for item in doc.get('pending_tokens', []):
            if item.get('t') == token:
                ts = item.get('ts')
                if ts is None or ts.replace(tzinfo=None) >= cutoff:
                    valid = True
                    break
        if valid:
            await self.col.update_one(
                {'id': int(id)},
                {'$pull': {'pending_tokens': {'t': token}}},
            )
        return valid

    async def delete_user(self, id: int):
        """Remove permanently deactivated user accounts from DB."""
        await self.col.delete_one({'id': int(id)})

    async def disable_chat(self, chat, reason="No Reason"):
        chat_status = dict(is_disabled=True, reason=reason)
        await self.grp.update_one({'id': int(chat)}, {'$set': {'chat_status': chat_status}})

    async def get_all_chats(self):
        return self.grp.find({})

    async def get_db_stats(self):
        stats = await self.db.command("dbstats")
        data_size = stats.get('dataSize', 0)
        storage_size = stats.get('storageSize', 0)
        index_size = stats.get('indexSize', 0)
        total_size = stats.get('totalSize', storage_size + index_size)
        return {
            'data_size': data_size,
            'storage_size': storage_size,
            'index_size': index_size,
            'total_size': total_size,
        }

    async def get_user_group_audit_stats(self):
        """Count corrupt and duplicate user/group documents."""
        corrupt_user_filter = {
            '$or': [
                {'id': {'$exists': False}},
                {'id': None},
                {'id': {'$not': {'$type': 'number'}}},
                {'ban_status': {'$exists': False}},
                {'ban_status': None},
            ]
        }
        corrupt_group_filter = {
            '$or': [
                {'id': {'$exists': False}},
                {'id': None},
                {'id': {'$not': {'$type': 'number'}}},
                {'chat_status': {'$exists': False}},
                {'chat_status': None},
            ]
        }

        corrupt_users = await self.col.count_documents(corrupt_user_filter)
        corrupt_groups = await self.grp.count_documents(corrupt_group_filter)

        dup_users_agg = await self.col.aggregate([
            {'$match': {'id': {'$type': 'number'}}},
            {'$group': {'_id': '$id', 'count': {'$sum': 1}}},
            {'$match': {'count': {'$gt': 1}}},
            {'$group': {'_id': None, 'extra': {'$sum': {'$subtract': ['$count', 1]}}}},
        ], allowDiskUse=True).to_list(length=1)
        dup_groups_agg = await self.grp.aggregate([
            {'$match': {'id': {'$type': 'number'}}},
            {'$group': {'_id': '$id', 'count': {'$sum': 1}}},
            {'$match': {'count': {'$gt': 1}}},
            {'$group': {'_id': None, 'extra': {'$sum': {'$subtract': ['$count', 1]}}}},
        ], allowDiskUse=True).to_list(length=1)

        return {
            'corrupt_users': corrupt_users,
            'dup_users': (dup_users_agg or [{}])[0].get('extra', 0),
            'corrupt_groups': corrupt_groups,
            'dup_groups': (dup_groups_agg or [{}])[0].get('extra', 0),
        }

    async def clean_corrupt_users_groups(self):
        """Remove corrupt and duplicate user/group documents and rebuild indexes."""
        corrupt_user_filter = {
            '$or': [
                {'id': {'$exists': False}},
                {'id': None},
                {'id': {'$not': {'$type': 'number'}}},
                {'ban_status': {'$exists': False}},
                {'ban_status': None},
            ]
        }
        corrupt_group_filter = {
            '$or': [
                {'id': {'$exists': False}},
                {'id': None},
                {'id': {'$not': {'$type': 'number'}}},
                {'chat_status': {'$exists': False}},
                {'chat_status': None},
            ]
        }

        u_res = await self.col.delete_many(corrupt_user_filter)
        g_res = await self.grp.delete_many(corrupt_group_filter)

        dup_u_deleted = 0
        async for doc in self.col.aggregate([
            {'$match': {'id': {'$type': 'number'}}},
            {'$sort': {'last_active': -1, '_id': -1}},
            {'$group': {'_id': '$id', 'ids': {'$push': '$_id'}, 'count': {'$sum': 1}}},
            {'$match': {'count': {'$gt': 1}}},
        ], allowDiskUse=True):
            res = await self.col.delete_many({'_id': {'$in': doc['ids'][1:]}})
            dup_u_deleted += res.deleted_count

        dup_g_deleted = 0
        async for doc in self.grp.aggregate([
            {'$match': {'id': {'$type': 'number'}}},
            {'$sort': {'settings': -1, '_id': -1}},
            {'$group': {'_id': '$id', 'ids': {'$push': '$_id'}, 'count': {'$sum': 1}}},
            {'$match': {'count': {'$gt': 1}}},
        ], allowDiskUse=True):
            res = await self.grp.delete_many({'_id': {'$in': doc['ids'][1:]}})
            dup_g_deleted += res.deleted_count

        # Rebuild unique indexes now that duplicates are cleared
        await self.ensure_indexes()

        return {
            'corrupt_users_deleted': u_res.deleted_count,
            'dup_users_deleted': dup_u_deleted,
            'corrupt_groups_deleted': g_res.deleted_count,
            'dup_groups_deleted': dup_g_deleted,
        }

    async def get_bot_settings(self) -> dict:
        """Fetch global bot settings (all keys stored in UPPERCASE)."""
        doc = await self.bot_cfg.find_one({'_id': 'BOT_SETTINGS'})
        merged = dict(DEFAULT_BOT_SETTINGS)
        if doc:
            for k, v in doc.items():
                if k != '_id':
                    merged[str(k).upper()] = v
        return merged

    async def update_bot_setting(self, key: str, value):
        """Update a single global bot setting using UPPERCASE key."""
        upper_key = str(key).upper()
        await self.bot_cfg.update_one(
            {'_id': 'BOT_SETTINGS'},
            {'$set': {upper_key: value}},
            upsert=True,
        )

    async def reset_bot_settings(self) -> dict:
        """Reset all global bot settings back to env defaults."""
        await self.bot_cfg.replace_one(
            {'_id': 'BOT_SETTINGS'},
            {'_id': 'BOT_SETTINGS', **DEFAULT_BOT_SETTINGS},
            upsert=True,
        )
        return dict(DEFAULT_BOT_SETTINGS)

    async def get_promo_texts(self) -> list:
        """Return admin-configured custom promo texts."""
        doc = await self.bot_cfg.find_one({'_id': 'PROMO_TEXTS'})
        return list(doc.get('TEXTS', [])) if doc else []

    async def add_promo_text(self, text: str) -> int:
        """Append a custom promo text and return total count."""
        await self.bot_cfg.update_one(
            {'_id': 'PROMO_TEXTS'},
            {'$push': {'TEXTS': text}},
            upsert=True,
        )
        texts = await self.get_promo_texts()
        return len(texts)

    async def delete_promo_text(self, index: int) -> bool:
        """Delete a custom promo text by 0-based index."""
        texts = await self.get_promo_texts()
        if index < 0 or index >= len(texts):
            return False
        texts.pop(index)
        await self.bot_cfg.update_one(
            {'_id': 'PROMO_TEXTS'},
            {'$set': {'TEXTS': texts}},
            upsert=True,
        )
        return True

    async def get_random_active_targets(self, user_limit: int = 5, group_limit: int = 3):
        """Sample random non-banned users and non-disabled groups without loading full collections."""
        users = []
        groups = []
        if user_limit > 0:
            users = await self.col.aggregate([
                {'$match': {'ban_status.is_banned': {'$ne': True}, 'id': {'$type': 'number'}}},
                {'$sample': {'size': int(user_limit)}},
                {'$project': {'_id': 0, 'id': 1, 'name': 1}},
            ]).to_list(length=int(user_limit))
        if group_limit > 0:
            groups = await self.grp.aggregate([
                {'$match': {'chat_status.is_disabled': {'$ne': True}, 'id': {'$type': 'number'}}},
                {'$sample': {'size': int(group_limit)}},
                {'$project': {'_id': 0, 'id': 1, 'title': 1}},
            ]).to_list(length=int(group_limit))
        return [u['id'] for u in users], [g['id'] for g in groups]

    async def get_last_promo_at(self) -> float:
        """Return persisted Unix timestamp of last auto-promo cycle."""
        doc = await self.bot_cfg.find_one({'_id': 'AUTOMATION_STATE'})
        return float(doc.get('LAST_PROMO_AT', 0.0)) if doc else 0.0

    async def set_last_promo_at(self, ts: float):
        """Persist Unix timestamp of last auto-promo cycle across restarts."""
        await self.bot_cfg.update_one(
            {'_id': 'AUTOMATION_STATE'},
            {'$set': {'LAST_PROMO_AT': float(ts)}},
            upsert=True,
        )

    async def get_noaudio_state(self) -> dict:
        """Return persisted overnight /noaudio scan checkpoint."""
        doc = await self.bot_cfg.find_one({'_id': 'NOAUDIO_SCAN_STATE'})
        if not doc:
            return {'last_id': None, 'scanned': 0, 'skipped': 0, 'found': []}
        return {
            'last_id': doc.get('last_id'),
            'scanned': int(doc.get('scanned', 0)),
            'skipped': int(doc.get('skipped', 0)),
            'found': list(doc.get('found', [])),
        }

    async def save_noaudio_state(self, last_id, scanned: int, skipped: int, found: list):
        """Persist overnight /noaudio scan checkpoint (capped at 5000 found records)."""
        await self.bot_cfg.update_one(
            {'_id': 'NOAUDIO_SCAN_STATE'},
            {
                '$set': {
                    'last_id': last_id,
                    'scanned': int(scanned),
                    'skipped': int(skipped),
                    'found': found[:5000],
                }
            },
            upsert=True,
        )

    async def clear_noaudio_state(self):
        """Reset saved /noaudio overnight checkpoint."""
        await self.bot_cfg.delete_one({'_id': 'NOAUDIO_SCAN_STATE'})

    async def get_search_analytics(self) -> dict:
        """Load lightweight top-search term counts from bot_settings."""
        doc = await self.bot_cfg.find_one({'_id': 'SEARCH_ANALYTICS'})
        if not doc or not isinstance(doc.get('TERMS'), dict):
            return {}
        return dict(doc['TERMS'])

    async def save_search_analytics(self, terms: dict):
        """Persist capped top-search counts (max 100 keys) in a single tiny document."""
        top_items = dict(sorted(terms.items(), key=lambda kv: kv[1], reverse=True)[:100])
        await self.bot_cfg.update_one(
            {'_id': 'SEARCH_ANALYTICS'},
            {'$set': {'TERMS': top_items}},
            upsert=True,
        )


db = Database(mongo_client, DATABASE_NAME)
