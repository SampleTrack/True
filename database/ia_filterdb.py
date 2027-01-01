import base64
import hashlib
import logging
import re
from struct import pack

from pymongo.errors import DuplicateKeyError, OperationFailure
from pyrogram.file_id import FileId

from database.users_chats_db import mongo_client
from info import COLLECTION_NAME, DATABASE_NAME, USE_CAPTION_FILTER
from utils import (
    FILES_SIZE_CACHE,
    STATS_CACHE,
    TTLCache,
    get_bot_setting,
)

logger = logging.getLogger(__name__)
logger.setLevel(logging.INFO)

db = mongo_client[DATABASE_NAME]

SEARCH_CACHE = TTLCache(maxsize=600, ttl=180)
FILE_CACHE = TTLCache(maxsize=1200, ttl=300)

MB = 1024 * 1024
GB = 1024 * 1024 * 1024

SIZE_BOUNDARIES = [
    0,
    100 * MB,
    250 * MB,
    500 * MB,
    750 * MB,
    1 * GB,
    2 * GB,
]

CORRUPT_MEDIA_FILTER = {
    '$or': [
        {'file_size': {'$lte': 0}},
        {'file_size': {'$exists': False}},
        {'file_size': None},
        {'file_name': {'$exists': False}},
        {'file_name': None},
        {'file_name': ''},
        {'file_type': {'$nin': ['document', 'video', 'audio']}},
    ]
}

BAD_NAME_FILTER = {
    '$or': [
        {'file_name': {'$in': ['Unknown', 'None', '']}},
        {'file_name': {'$regex': r'^.{0,2}$'}},
        {'file_name': {'$not': {'$regex': r'[a-zA-Z0-9]'}}},
        {
            'file_name': {
                '$regex': r'^(video|document|doc|file|audio|voice|untitled|vid|img|aud|pxl|dji|mov|clip|record|screen[ _-]?recording)[ _\-0-9]*(\.[a-z0-9]{1,5})?$',
                '$options': 'i',
            }
        },
    ]
}

_MOVIE_VIDEO_EXT_RE = r'(mp4|m4v)$'
_MOVIE_VIDEO_EXT_PY = re.compile(r'(?:\.| )' + _MOVIE_VIDEO_EXT_RE, re.IGNORECASE)
_EXCLUDED_VIDEO_EXT_PY = re.compile(r'(?:\.| )(mkv|avi|mov|webm|ts|flv|wmv|mpg|mpeg|3gp|vob)$', re.IGNORECASE)
_NON_MOBILE_MIME_RE = r'^(audio|image|text)/|video/(x-matroska|matroska|quicktime|webm|x-msvideo|x-flv|mp2t|mpeg|x-ms-wmv)'

NON_VIDEO_FILTER = {
    '$or': [
        {'file_type': 'audio'},
        {'mime_type': {'$regex': _NON_MOBILE_MIME_RE, '$options': 'i'}},
        {'file_name': {'$regex': r'[\s\.](mkv|avi|mov|webm|ts|flv|wmv|mpg|mpeg|3gp|vob)$', '$options': 'i'}},
        {
            'file_type': 'document',
            'mime_type': {'$not': {'$regex': r'^video/(mp4|x-m4v)$', '$options': 'i'}},
            'file_name': {'$not': {'$regex': _MOVIE_VIDEO_EXT_RE, '$options': 'i'}},
        },
    ]
}

NO_AUDIO_KEYWORD_FILTER = {
    'file_name': {'$regex': r'\b(no[ _\-]?audio|without[ _\-]?audio|no[ _\-]?sound|muted?|silent)\b', '$options': 'i'}
}

_GENERIC_NAME_RE = re.compile(
    r'^(video|document|doc|file|audio|voice|untitled|vid|img|aud|pxl|dji|mov|clip|record|screen[ _-]?recording)[ _\-0-9]*(\.[a-z0-9]{1,5})?$',
    re.IGNORECASE,
)

_MEDIA_PROJECTION = {
    '_id': 1,
    'file_name': 1,
    'file_size': 1,
    'file_type': 1,
    'mime_type': 1,
    'caption': 1,
}


class MediaFile:
    """Lightweight attribute wrapper over Motor documents (replaces uMongo overhead)."""

    __slots__ = ('file_id', 'file_name', 'file_size', 'file_type', 'mime_type', 'caption')

    def __init__(self, doc: dict):
        self.file_id = doc.get('_id')
        self.file_name = doc.get('file_name') or ''
        self.file_size = doc.get('file_size') or 0
        self.file_type = doc.get('file_type')
        self.mime_type = doc.get('mime_type')
        self.caption = doc.get('caption')


class Media:
    """Direct Motor collection wrapper preserving backward compatibility without uMongo."""

    collection = db[COLLECTION_NAME]

    @classmethod
    async def ensure_indexes(cls):
        existing_info = await cls.collection.index_information()
        has_text_index = any(info.get('weights') for info in existing_info.values())
        existing_prefixes = {
            tuple(info.get('key', ()))[:1]
            for info in existing_info.values()
            if info.get('key')
        }

        if not has_text_index:
            try:
                await cls.collection.create_index([('file_name', 'text')])
            except OperationFailure as e:
                if e.code in (85, 86, 11000):
                    logger.warning(f"Skipping text index creation on {cls.collection.name}: {e}")
                else:
                    raise

        for field in ('file_type', 'file_size'):
            if ((field, 1),) in existing_prefixes:
                continue
            try:
                await cls.collection.create_index(field)
            except OperationFailure as e:
                if e.code in (85, 86, 11000):
                    logger.warning(f"Skipping index creation on {cls.collection.name}.{field}: {e}")
                else:
                    raise

    @classmethod
    async def count_documents(cls, filter_doc: dict) -> int:
        return await cls.collection.count_documents(filter_doc)

    @classmethod
    def find(cls, filter_doc: dict, projection=None):
        return cls.collection.find(filter_doc, projection)


def invalidate_media_cache():
    SEARCH_CACHE.clear()
    FILE_CACHE.clear()
    FILES_SIZE_CACHE.clear()
    STATS_CACHE.clear()


def is_valid_media_record(file_name: str, file_size, file_type) -> bool:
    """Return False if file metadata is corrupt or unsearchable."""
    if not file_size or file_size <= 0:
        return False
    if file_type not in ('document', 'video', 'audio'):
        return False
    if not file_name or len(file_name) < 3 or file_name in ('Unknown', 'None'):
        return False
    if not re.search(r'[a-zA-Z0-9]', file_name):
        return False
    if _GENERIC_NAME_RE.match(file_name):
        return False
    return True


def is_allowed_video_media(file_name: str, file_size, file_type: str, mime_type: str = None) -> bool:
    """Return True only for Telegram-playable mobile video formats (MP4/M4V)."""
    if not is_valid_media_record(file_name, file_size, file_type):
        return False
    if file_type == 'audio':
        return False
    mime = (mime_type or '').lower().strip()
    if mime and re.match(_NON_MOBILE_MIME_RE, mime, re.IGNORECASE):
        return False
    if _EXCLUDED_VIDEO_EXT_PY.search(file_name):
        return False
    if file_type == 'video':
        return not mime or mime in ('video/mp4', 'video/x-m4v')
    if file_type == 'document':
        if mime in ('video/mp4', 'video/x-m4v'):
            return True
        return bool(_MOVIE_VIDEO_EXT_PY.search(file_name))
    return False


async def save_file(media, skip_criteria: bool = False):
    """Save file in database after validating video, name, size, and duplicate criteria."""
    if not getattr(media, 'file_id', None):
        return False, 2

    raw_name = media.file_name or (media.caption[:100] if media.caption else None) or ""
    file_name = " ".join(re.sub(r"(_|\-|\.|\+)", " ", str(raw_name)).split())
    file_size = getattr(media, 'file_size', 0)
    file_type = getattr(media, 'file_type', None)
    mime_type = getattr(media, 'mime_type', None)

    if not skip_criteria and not is_allowed_video_media(file_name, file_size, file_type, mime_type):
        logger.warning(f"Rejected non-video/invalid media: name={file_name!r}, size={file_size}, type={file_type}, mime={mime_type}")
        return False, 2

    file_id = unpack_new_file_id(media.file_id)

    # Uses file_size_1 B-tree index first, avoiding full collection scan
    if await Media.collection.find_one({'file_size': int(file_size), 'file_name': file_name}, {'_id': 1}):
        logger.warning(f'{raw_name} is already saved in database (duplicate name+size)')
        return False, 0

    cap_obj = getattr(media, 'caption', None)
    raw_caption = getattr(cap_obj, 'html', cap_obj) if cap_obj else None
    if raw_caption and len(raw_caption) > 1024:
        raw_caption = raw_caption[:1024]

    doc = {
        '_id': file_id,
        'file_name': file_name,
        'file_size': int(file_size),
        'file_type': file_type,
        'mime_type': mime_type,
        'caption': raw_caption,
    }

    try:
        await Media.collection.insert_one(doc)
    except DuplicateKeyError:
        logger.warning(f'{raw_name} is already saved in database')
        return False, 0
    except Exception:
        logger.exception('Error occurred while saving file in database')
        return False, 2

    invalidate_media_cache()
    logger.info(f'{raw_name} is saved to database')
    return True, 1


async def delete_file_by_id(file_id: str) -> bool:
    """Auto-prune a dead/corrupt file record from DB and invalidate caches."""
    res = await Media.collection.delete_one({'_id': file_id})
    if res.deleted_count:
        invalidate_media_cache()
        return True
    return False


def _rank_results(files, query: str):
    """Sort results so most accurate matches (exact, prefix, phrase, word order) appear first."""
    if not query or len(files) <= 1:
        return files
    q_lower = query.lower().strip()
    words = [w for w in q_lower.split() if w]
    ordered_re = re.compile(r'.*'.join(re.escape(w) for w in words), re.IGNORECASE) if words else None

    def _score(doc):
        name = (getattr(doc, 'file_name', '') or '').lower().strip()
        if name == q_lower:
            tier = 0
        elif name.startswith(q_lower):
            tier = 1
        elif q_lower in name:
            tier = 2
        elif ordered_re and ordered_re.search(name):
            tier = 3
        else:
            tier = 4
        return (tier, len(name))

    return sorted(files, key=_score)


async def get_search_results(query, file_type=None, max_results=10, offset=0, filter=False):
    """For given query return (results, next_offset, total_results) ranked by accuracy."""
    query = (query or "").strip()
    clean_query = re.sub(r'[_\-\.\+]+', ' ', query).strip()
    words = [w for w in clean_query.split() if w]
    use_caption = bool(get_bot_setting('USE_CAPTION_FILTER', USE_CAPTION_FILTER))
    cache_key = (clean_query.lower(), file_type or None, max_results, offset, use_caption)
    cached = SEARCH_CACHE.get(cache_key)
    if cached is not None:
        return cached

    col = Media.collection

    async def _run(search_filter, text_sort=False, rank_query=None):
        total_results = await col.count_documents(search_filter)
        if total_results == 0:
            return [], '', 0
        next_offset = offset + max_results
        if next_offset >= total_results:
            next_offset = ''

        if text_sort:
            proj = {**_MEDIA_PROJECTION, 'score': {'$meta': 'textScore'}}
            cursor = col.find(search_filter, proj).sort([('score', {'$meta': 'textScore'})])
        else:
            cursor = col.find(search_filter, _MEDIA_PROJECTION).sort('$natural', -1)

        if rank_query and offset == 0 and total_results > max_results:
            fetch_len = min(60, total_results)
            raw_docs = await cursor.limit(fetch_len).to_list(length=fetch_len)
            files = _rank_results([MediaFile(d) for d in raw_docs], rank_query)[:max_results]
        else:
            raw_docs = await cursor.skip(offset).limit(max_results).to_list(length=max_results)
            files = [MediaFile(d) for d in raw_docs]
            if rank_query and offset == 0:
                files = _rank_results(files, rank_query)
        return files, next_offset, total_results

    # 0. Instant 0-sec latest-to-oldest path when query is empty (e.g. "@botname ")
    if not words:
        empty_filter = {'file_type': file_type} if file_type else {}
        if not file_type:
            total_results = await col.estimated_document_count()
        else:
            total_results = await col.count_documents(empty_filter)
        if total_results == 0:
            return [], '', 0
        next_offset = offset + max_results
        if next_offset >= total_results:
            next_offset = ''
        raw_docs = await col.find(empty_filter, _MEDIA_PROJECTION).sort('$natural', -1).skip(offset).limit(max_results).to_list(length=max_results)
        return [MediaFile(d) for d in raw_docs], next_offset, total_results

    # 1. Fast & accurate AND $text search sorted by textScore when caption filter is off
    if words and not use_caption:
        and_terms = ' '.join(f'"{w.replace(chr(34), "")}"' for w in words)
        text_filter = {'$text': {'$search': and_terms}}
        if file_type:
            text_filter['file_type'] = file_type
        files, next_offset, total_results = await _run(text_filter, text_sort=True, rank_query=clean_query)
        if total_results > 0:
            res = (files, next_offset, total_results)
            SEARCH_CACHE[cache_key] = res
            return res

    # 2. Ordered regex (handles partial words like "aveng" & caption filter)
    if len(words) == 1:
        escaped = re.escape(words[0])
        raw_pattern = r'(\b|[\.\+\-_])' + escaped + r'(\b|[\.\+\-_])'
    else:
        raw_pattern = r'.*[\s\.\+\-_]?'.join(re.escape(w) for w in words)

    try:
        regex = re.compile(raw_pattern, flags=re.IGNORECASE)
    except re.error:
        return [], '', 0

    search_filter = {'$or': [{'file_name': regex}, {'caption': regex}]} if use_caption else {'file_name': regex}
    if file_type:
        search_filter['file_type'] = file_type

    files, next_offset, total_results = await _run(search_filter, text_sort=False, rank_query=clean_query)
    if total_results > 0 or len(words) <= 1:
        res = (files, next_offset, total_results)
        SEARCH_CACHE[cache_key] = res
        return res

    # 3. Unordered all-words lookahead regex (e.g. "2024 pushpa" matches "Pushpa 2 2024")
    try:
        unordered_pat = ''.join(f'(?=.*{re.escape(w)})' for w in words)
        u_regex = re.compile(unordered_pat, flags=re.IGNORECASE)
        u_filter = {'$or': [{'file_name': u_regex}, {'caption': u_regex}]} if use_caption else {'file_name': u_regex}
        if file_type:
            u_filter['file_type'] = file_type
        res = await _run(u_filter, text_sort=False, rank_query=clean_query)
        SEARCH_CACHE[cache_key] = res
        return res
    except re.error:
        return [], '', 0


async def get_file_details(query):
    cached = FILE_CACHE.get(query)
    if cached is not None:
        return cached
    doc = await Media.collection.find_one({'_id': query}, _MEDIA_PROJECTION)
    res = [MediaFile(doc)] if doc else []
    if res:
        FILE_CACHE[query] = res
    return res


async def get_total_files_size() -> int:
    """Return cached sum of file_size across all indexed media documents."""
    cached = FILES_SIZE_CACHE.get('total')
    if cached is not None:
        return cached
    agg = await Media.collection.aggregate(
        [{'$group': {'_id': None, 'size': {'$sum': {'$ifNull': ['$file_size', 0]}}}}],
        allowDiskUse=True,
    ).to_list(length=1)
    total = agg[0].get('size', 0) if agg else 0
    FILES_SIZE_CACHE['total'] = total
    return total


def _media_key_digest(name, size) -> bytes:
    """Collision-safe 16-byte blake2b digest for streaming duplicate detection."""
    payload = f"{name}\x00{size}".encode('utf-8', errors='replace')
    return hashlib.blake2b(payload, digest_size=16).digest()


async def _count_duplicates_streaming(col) -> int:
    """Count extra duplicate (file_name, file_size) docs without MongoDB $group RAM limits."""
    seen = set()
    extra = 0
    cursor = col.find({}, {'_id': 0, 'file_name': 1, 'file_size': 1}).batch_size(2000)
    async for doc in cursor:
        key = _media_key_digest(doc.get('file_name'), doc.get('file_size'))
        if key in seen:
            extra += 1
        else:
            seen.add(key)
    return extra


async def _find_duplicate_ids_streaming(col, limit: int = 0):
    """Find extra duplicate _ids (or sample dicts) safely without hash collisions."""
    seen = set()
    dup_ids = []
    sample_counts = {}
    cursor = col.find({}, {'file_name': 1, 'file_size': 1}).batch_size(2000)
    async for doc in cursor:
        name = doc.get('file_name')
        size = doc.get('file_size')
        key = _media_key_digest(name, size)
        if key in seen:
            dup_ids.append(doc['_id'])
            if limit and len(sample_counts) < limit:
                sample_counts[key] = (name, size, sample_counts.get(key, (name, size, 1))[2] + 1)
        else:
            seen.add(key)
    if limit:
        return [
            {'file_name': n, 'file_size': s or 0, 'file_type': f"x{c}"}
            for n, s, c in list(sample_counts.values())[:limit]
        ]
    return dup_ids


async def get_media_audit_stats():
    """Return size-bucket breakdown and cleanup category counts safely."""
    col = Media.collection
    pipeline = [
        {
            '$facet': {
                'buckets': [
                    {'$match': {'file_size': {'$gte': 0}}},
                    {
                        '$bucket': {
                            'groupBy': '$file_size',
                            'boundaries': SIZE_BOUNDARIES,
                            'default': '2gb_plus',
                            'output': {
                                'count': {'$sum': 1},
                                'size': {'$sum': '$file_size'},
                            },
                        }
                    },
                ],
                'corrupt': [
                    {'$match': CORRUPT_MEDIA_FILTER},
                    {'$count': 'count'},
                ],
                'bad_name': [
                    {'$match': BAD_NAME_FILTER},
                    {'$count': 'count'},
                ],
                'audio': [
                    {'$match': {'file_type': 'audio'}},
                    {'$group': {'_id': None, 'count': {'$sum': 1}, 'size': {'$sum': {'$ifNull': ['$file_size', 0]}}}},
                ],
                'non_video': [
                    {'$match': NON_VIDEO_FILTER},
                    {'$group': {'_id': None, 'count': {'$sum': 1}, 'size': {'$sum': {'$ifNull': ['$file_size', 0]}}}},
                ],
                'total': [
                    {'$group': {'_id': None, 'count': {'$sum': 1}, 'size': {'$sum': {'$ifNull': ['$file_size', 0]}}}},
                ],
            }
        }
    ]
    agg = await col.aggregate(pipeline, allowDiskUse=True).to_list(length=1)
    data = agg[0] if agg else {}

    try:
        dup_agg = await col.aggregate(
            [
                {'$group': {'_id': {'name': '$file_name', 'size': '$file_size'}, 'count': {'$sum': 1}}},
                {'$match': {'count': {'$gt': 1}}},
                {'$group': {'_id': None, 'extra': {'$sum': {'$subtract': ['$count', 1]}}}},
            ],
            allowDiskUse=True,
        ).to_list(length=1)
        dup_count = (dup_agg or [{}])[0].get('extra', 0)
    except Exception:
        dup_count = await _count_duplicates_streaming(col)

    bucket_map = {item['_id']: item for item in data.get('buckets', [])}
    total_info = (data.get('total') or [{}])[0]
    audio_info = (data.get('audio') or [{}])[0]
    nv_info = (data.get('non_video') or [{}])[0]

    return {
        'total_count': total_info.get('count', 0),
        'total_size': total_info.get('size', 0),
        'buckets': {
            'lt_100mb': bucket_map.get(0, {'count': 0, 'size': 0}),
            '100_250mb': bucket_map.get(100 * MB, {'count': 0, 'size': 0}),
            '250_500mb': bucket_map.get(250 * MB, {'count': 0, 'size': 0}),
            '500_750mb': bucket_map.get(500 * MB, {'count': 0, 'size': 0}),
            '750_1gb': bucket_map.get(750 * MB, {'count': 0, 'size': 0}),
            '1_2gb': bucket_map.get(1 * GB, {'count': 0, 'size': 0}),
            '2gb_plus': bucket_map.get('2gb_plus', {'count': 0, 'size': 0}),
        },
        'corrupt_count': (data.get('corrupt') or [{}])[0].get('count', 0),
        'bad_name_count': (data.get('bad_name') or [{}])[0].get('count', 0),
        'audio_count': audio_info.get('count', 0),
        'audio_size': audio_info.get('size', 0),
        'non_video_count': nv_info.get('count', 0),
        'non_video_size': nv_info.get('size', 0),
        'duplicate_count': dup_count,
    }


async def get_media_sample(category: str, limit: int = 200):
    """Fetch sample filenames for admin preview before deleting."""
    col = Media.collection
    if category == 'corrupt':
        docs = await col.find(CORRUPT_MEDIA_FILTER, {'file_name': 1, 'file_size': 1, 'file_type': 1}).limit(limit).to_list(length=limit)
    elif category == 'bad_name':
        docs = await col.find(BAD_NAME_FILTER, {'file_name': 1, 'file_size': 1, 'file_type': 1}).limit(limit).to_list(length=limit)
    elif category == 'lt_100mb':
        docs = await col.find({'file_size': {'$lt': 100 * MB}}, {'file_name': 1, 'file_size': 1, 'file_type': 1}).limit(limit).to_list(length=limit)
    elif category == 'audio':
        docs = await col.find({'file_type': 'audio'}, {'file_name': 1, 'file_size': 1, 'file_type': 1}).limit(limit).to_list(length=limit)
    elif category == 'non_video':
        docs = await col.find(NON_VIDEO_FILTER, {'file_name': 1, 'file_size': 1, 'file_type': 1}).limit(limit).to_list(length=limit)
    elif category == 'duplicates':
        try:
            pipeline = [
                {'$group': {'_id': {'name': '$file_name', 'size': '$file_size'}, 'count': {'$sum': 1}}},
                {'$match': {'count': {'$gt': 1}}},
                {'$limit': limit},
            ]
            groups = await col.aggregate(pipeline, allowDiskUse=True).to_list(length=limit)
            docs = [{'file_name': g['_id'].get('name'), 'file_size': g['_id'].get('size', 0), 'file_type': f"x{g['count']}"} for g in groups]
        except Exception:
            docs = await _find_duplicate_ids_streaming(col, limit=limit)
    else:
        docs = []
    return docs


async def delete_media_category(category: str) -> int:
    """Delete media matching a cleanup category and clear caches."""
    col = Media.collection
    deleted = 0
    if category == 'corrupt':
        res = await col.delete_many(CORRUPT_MEDIA_FILTER)
        deleted = res.deleted_count
    elif category == 'bad_name':
        res = await col.delete_many(BAD_NAME_FILTER)
        deleted = res.deleted_count
    elif category == 'lt_100mb':
        res = await col.delete_many({'file_size': {'$lt': 100 * MB}})
        deleted = res.deleted_count
    elif category == 'audio':
        res = await col.delete_many({'file_type': 'audio'})
        deleted = res.deleted_count
    elif category == 'non_video':
        res = await col.delete_many(NON_VIDEO_FILTER)
        deleted = res.deleted_count
    elif category == 'duplicates':
        try:
            pipeline = [
                {'$group': {'_id': {'name': '$file_name', 'size': '$file_size'}, 'ids': {'$push': '$_id'}, 'count': {'$sum': 1}}},
                {'$match': {'count': {'$gt': 1}}},
            ]
            dup_ids = []
            async for doc in col.aggregate(pipeline, allowDiskUse=True):
                dup_ids.extend(doc['ids'][1:])
                if len(dup_ids) >= 1000:
                    res = await col.delete_many({'_id': {'$in': dup_ids}})
                    deleted += res.deleted_count
                    dup_ids.clear()
            if dup_ids:
                res = await col.delete_many({'_id': {'$in': dup_ids}})
                deleted += res.deleted_count
        except Exception:
            dup_ids = await _find_duplicate_ids_streaming(col)
            for i in range(0, len(dup_ids), 1000):
                res = await col.delete_many({'_id': {'$in': dup_ids[i:i + 1000]}})
                deleted += res.deleted_count

    if deleted > 0:
        invalidate_media_cache()
    return deleted


def encode_file_id(s: bytes) -> str:
    r = b""
    n = 0
    for i in s + bytes([22]) + bytes([4]):
        if i == 0:
            n += 1
        else:
            if n:
                r += b"\x00" + bytes([n])
                n = 0
            r += bytes([i])
    return base64.urlsafe_b64encode(r).decode().rstrip("=")


def unpack_new_file_id(new_file_id) -> str:
    """Return compact URL-safe file_id from Pyrogram file_id."""
    decoded = FileId.decode(new_file_id)
    return encode_file_id(
        pack(
            "<iiqq",
            int(decoded.file_type),
            decoded.dc_id,
            decoded.media_id,
            decoded.access_hash,
        )
    )
