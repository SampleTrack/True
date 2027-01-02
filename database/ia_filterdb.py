import base64
import difflib
import logging
import re
from struct import pack

from pymongo.errors import DuplicateKeyError, OperationFailure
from pyrogram.file_id import FileId

from database.users_chats_db import mongo_client
from info import COLLECTION_NAME, DATABASE_NAME, USE_CAPTION_FILTER
from utils import (
    COMPILED_LANG_RES,
    COMPILED_QUALITY_RES,
    FILES_SIZE_CACHE,
    LANG_REGEX,
    QUALITY_REGEX,
    SIZE_RANGES,
    SPELL_CACHE,
    STATS_CACHE,
    TTLCache,
    get_bot_setting,
    normalize_search_query,
    parse_search_query,
)

logger = logging.getLogger(__name__)
logger.setLevel(logging.INFO)

db = mongo_client[DATABASE_NAME]

POOL_LIMIT = 500
SEARCH_CACHE = TTLCache(maxsize=800, ttl=180)
POOL_CACHE = TTLCache(maxsize=250, ttl=300)
SUB_POOL_CACHE = TTLCache(maxsize=250, ttl=300)
FILE_CACHE = TTLCache(maxsize=1500, ttl=300)
TITLE_CACHE = TTLCache(maxsize=2, ttl=1800)

_NON_MEDIA_EXT_RE = r'(zip|rar|7z|tar|gz|pdf|txt|srt|ass|vtt|sub|nfo|apk|exe|msi|iso|img|jpg|jpeg|png|gif|webp|bmp|svg|html|htm|json|xml|doc|docx|xls|xlsx|ppt|pptx|torrent)$'
_NON_MEDIA_EXT_PY = re.compile(r'(?:\.| )' + _NON_MEDIA_EXT_RE, re.IGNORECASE)
_NON_MEDIA_MIME_RE = r'^(image|text)/|application/(zip|x-rar|x-7z|pdf|octet-stream|vnd\.android\.package-archive|x-msdownload|x-bittorrent|json|xml)'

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
    POOL_CACHE.clear()
    SUB_POOL_CACHE.clear()
    FILE_CACHE.clear()
    FILES_SIZE_CACHE.clear()
    STATS_CACHE.clear()
    TITLE_CACHE.clear()
    SPELL_CACHE.clear()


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
    """Accept all valid document, video, and audio media; reject non-media files like zip, pdf, images, text, apk."""
    if not is_valid_media_record(file_name, file_size, file_type):
        return False
    mime = (mime_type or '').lower().strip()
    if mime and re.match(_NON_MEDIA_MIME_RE, mime, re.IGNORECASE):
        return False
    if _NON_MEDIA_EXT_PY.search(file_name):
        return False
    return file_type in ('document', 'video', 'audio')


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


async def wipe_all_media() -> int:
    """Instantly drop all indexed media documents, recreate minimal indexes, and clear caches."""
    before_count = await Media.collection.count_documents({})
    try:
        await Media.collection.drop()
    except OperationFailure as e:
        if getattr(e, 'code', None) != 26:
            raise
    await Media.ensure_indexes()
    invalidate_media_cache()
    return int(before_count)


_EXTRA_NOISE_RE = re.compile(r'\b(trailer|teaser|promo|preview|sample|making|deleted scene)\b', re.IGNORECASE)
_QUERY_EXTRA_WORDS = frozenset({'trailer', 'teaser', 'promo', 'preview', 'sample', 'making'})


def _slice_page(files, total_results: int, offset: int, max_results: int):
    page = list(files[offset:offset + max_results])
    next_offset = offset + max_results
    if next_offset >= total_results:
        next_offset = ''
    return page, next_offset, int(total_results)


def _rank_results(files, parsed: dict, quality: str = None, lang: str = None):
    """Weighted accuracy scorer so exact, word-prefix, phrase, and tag-matched titles always appear first."""
    q_lower = (parsed.get("query") or "").lower().strip()
    words = parsed.get("words") or []
    if not q_lower or len(files) <= 1:
        return files

    ordered_re = re.compile(r'.*'.join(re.escape(w) for w in words), re.IGNORECASE) if words else None
    word_res = [re.compile(r'\b' + re.escape(w) + r'\b', re.IGNORECASE) for w in words]
    hint_year = parsed.get("year")
    hint_q = quality or parsed.get("quality")
    hint_l = lang or parsed.get("lang")
    q_re = COMPILED_QUALITY_RES.get(hint_q)
    l_re = COMPILED_LANG_RES.get(hint_l)
    demote_extras = not any(w in _QUERY_EXTRA_WORDS for w in words)

    def _score(doc):
        raw_name = getattr(doc, 'file_name', '') or ''
        norm_name = normalize_search_query(raw_name)
        pts = 0
        if norm_name == q_lower:
            pts += 1000
        elif norm_name.startswith(q_lower + ' '):
            pts += 750
        elif norm_name.startswith(q_lower):
            pts += 550
        elif q_lower in norm_name:
            pts += 400
        if words and all(wr.search(norm_name) for wr in word_res):
            pts += 250
        if ordered_re and ordered_re.search(norm_name):
            pts += 150
        if hint_year and hint_year in norm_name:
            pts += 120
        if q_re and (q_re.search(raw_name) or q_re.search(norm_name)):
            pts += 120
        if l_re and (l_re.search(raw_name) or l_re.search(norm_name)):
            pts += 120
        if demote_extras and _EXTRA_NOISE_RE.search(norm_name):
            pts -= 300
        # Slight preference for cleaner, shorter filenames on ties
        return (-pts, len(norm_name))

    return sorted(files, key=_score)


def _filter_media_in_ram(files, quality=None, size=None, lang=None, include_caption: bool = False):
    """Sub-millisecond in-memory Quality / Size / Language filter over cached MediaFile candidates."""
    q_re = COMPILED_QUALITY_RES.get(quality) if quality else None
    l_re = COMPILED_LANG_RES.get(lang) if lang else None
    sz_bounds = SIZE_RANGES.get(size) if size else None
    if not q_re and not l_re and not sz_bounds:
        return files

    min_b = sz_bounds[0] if sz_bounds else 0
    max_b = sz_bounds[1] if sz_bounds else None
    out = []
    for doc in files:
        if sz_bounds:
            fsz = int(getattr(doc, 'file_size', 0) or 0)
            if fsz < min_b or (max_b is not None and fsz >= max_b):
                continue
        if q_re or l_re:
            hay = getattr(doc, 'file_name', '') or ''
            if include_caption:
                cap = getattr(doc, 'caption', None)
                if cap:
                    hay = f"{hay} {cap}"
            if q_re and not q_re.search(hay):
                continue
            if l_re and not l_re.search(hay):
                continue
        out.append(doc)
    return out


def _apply_facets(filter_doc: dict, file_type=None, quality=None, lang=None, size=None, include_caption: bool = False):
    clauses = [filter_doc] if filter_doc else []
    if file_type:
        clauses.append({'file_type': file_type})
    if size and size in SIZE_RANGES:
        min_b, max_b = SIZE_RANGES[size]
        rng = {'$gte': min_b}
        if max_b is not None:
            rng['$lt'] = max_b
        clauses.append({'file_size': rng})
    if quality and quality in QUALITY_REGEX:
        q_clause = {'file_name': {'$regex': QUALITY_REGEX[quality], '$options': 'i'}}
        if include_caption:
            q_clause = {'$or': [q_clause, {'caption': {'$regex': QUALITY_REGEX[quality], '$options': 'i'}}]}
        clauses.append(q_clause)
    if lang and lang in LANG_REGEX:
        l_clause = {'file_name': {'$regex': LANG_REGEX[lang], '$options': 'i'}}
        if include_caption:
            l_clause = {'$or': [l_clause, {'caption': {'$regex': LANG_REGEX[lang], '$options': 'i'}}]}
        clauses.append(l_clause)
    if not clauses:
        return {}
    if len(clauses) == 1:
        return clauses[0]
    return {'$and': clauses}


async def _fetch_pool_stages(
    col,
    parsed: dict,
    file_type=None,
    quality=None,
    size=None,
    lang=None,
    use_caption: bool = False,
    limit: int = POOL_LIMIT,
    skip_offset: int = 0,
):
    words = parsed["words"]
    core_words = parsed["core_words"]

    async def _run_stage(base_filter, text_sort: bool = False):
        search_filter = _apply_facets(
            base_filter,
            file_type=file_type,
            quality=quality,
            lang=lang,
            size=size,
            include_caption=use_caption,
        )
        if text_sort:
            proj = {**_MEDIA_PROJECTION, 'score': {'$meta': 'textScore'}}
            cursor = col.find(search_filter, proj).sort([('score', {'$meta': 'textScore'})])
        else:
            cursor = col.find(search_filter, _MEDIA_PROJECTION).sort('$natural', -1)

        if skip_offset > 0:
            cursor = cursor.skip(skip_offset)
        raw_docs = await cursor.limit(limit).to_list(length=limit)
        if not raw_docs:
            return None

        if len(raw_docs) < limit:
            total = skip_offset + len(raw_docs)
            complete = (skip_offset == 0)
        else:
            total = await col.count_documents(search_filter)
            complete = (skip_offset == 0 and total <= limit)

        files = [MediaFile(d) for d in raw_docs]
        if skip_offset == 0:
            files = _rank_results(files, parsed, quality=quality, lang=lang)
        return {"files": files, "total": int(total), "complete": complete, "offset": skip_offset}

    # 1. Fast AND $text search sorted by textScore (uses existing $text index)
    if not use_caption:
        and_terms = ' '.join(f'"{w.replace(chr(34), "")}"' for w in words)
        res = await _run_stage({'$text': {'$search': and_terms}}, text_sort=True)
        if res:
            return res

    # 2. Ordered regex (handles partial words like "aveng" & caption filter)
    if len(words) == 1:
        raw_pattern = r'(\b|[\.\+\-_])' + re.escape(words[0]) + r'(\b|[\.\+\-_])'
    else:
        raw_pattern = r'.*[\s\.\+\-_]?'.join(re.escape(w) for w in words)
    try:
        regex = re.compile(raw_pattern, flags=re.IGNORECASE)
        base = {'$or': [{'file_name': regex}, {'caption': regex}]} if use_caption else {'file_name': regex}
        res = await _run_stage(base, text_sort=False)
        if res:
            return res
    except re.error:
        pass

    # 3. Unordered all-words lookahead regex (e.g. "2024 pushpa" matches "Pushpa 2 2024")
    if len(words) > 1:
        try:
            u_pat = ''.join(f'(?=.*{re.escape(w)})' for w in words)
            u_regex = re.compile(u_pat, flags=re.IGNORECASE)
            u_base = {'$or': [{'file_name': u_regex}, {'caption': u_regex}]} if use_caption else {'file_name': u_regex}
            res = await _run_stage(u_base, text_sort=False)
            if res:
                return res
        except re.error:
            pass

    # 4. Relaxed core-terms fallback (drops year/quality/lang tag when user over-specified query)
    if core_words and len(core_words) < len(words) and not use_caption:
        core_terms = ' '.join(f'"{w.replace(chr(34), "")}"' for w in core_words)
        res = await _run_stage({'$text': {'$search': core_terms}}, text_sort=True)
        if res:
            return res

    # 5. Substring fallback for single word typos/partials ("deadp" -> "Deadpool")
    if len(words) == 1 and len(words[0]) >= 3:
        try:
            sub_re = re.compile(re.escape(words[0]), flags=re.IGNORECASE)
            sub_base = {'$or': [{'file_name': sub_re}, {'caption': sub_re}]} if use_caption else {'file_name': sub_re}
            res = await _run_stage(sub_base, text_sort=False)
            if res:
                return res
        except re.error:
            pass

    return {"files": [], "total": 0, "complete": True, "offset": skip_offset}


async def get_search_results(
    query,
    file_type=None,
    max_results=10,
    offset=0,
    filter=False,
    quality=None,
    lang=None,
    size=None,
):
    """Multi-stage ranked search with RAM candidate pooling for microsecond facet filtering & paging."""
    parsed = parse_search_query(query or "")
    clean_query = parsed["query"]
    words = parsed["words"]
    use_caption = bool(get_bot_setting('USE_CAPTION_FILTER', USE_CAPTION_FILTER))
    cache_key = (clean_query, file_type or None, quality or None, size or None, lang or None, max_results, offset, use_caption)
    cached = SEARCH_CACHE.get(cache_key)
    if cached is not None:
        return cached

    col = Media.collection

    # 0. Instant 0-sec latest-to-oldest path when query is empty (e.g. "@botname ")
    if not words:
        empty_filter = _apply_facets({}, file_type=file_type, quality=quality, lang=lang, size=size, include_caption=use_caption)
        raw_docs = await col.find(empty_filter, _MEDIA_PROJECTION).sort('$natural', -1).skip(offset).limit(max_results).to_list(length=max_results)
        if not raw_docs:
            return [], '', 0
        if len(raw_docs) < max_results:
            total_results = offset + len(raw_docs)
        elif not empty_filter:
            total_results = await col.estimated_document_count()
        else:
            total_results = await col.count_documents(empty_filter)
        next_offset = offset + max_results
        if next_offset >= total_results:
            next_offset = ''
        return [MediaFile(d) for d in raw_docs], next_offset, total_results

    # 1. Fetch or reuse ranked base candidate pool (covers <= 500 matches completely in RAM)
    pool_key = (clean_query, file_type or None, use_caption)
    pool = POOL_CACHE.get(pool_key)
    if pool is None:
        pool = await _fetch_pool_stages(col, parsed, file_type=file_type, use_caption=use_caption, limit=POOL_LIMIT, skip_offset=0)
        POOL_CACHE[pool_key] = pool

    if pool["total"] == 0:
        res = ([], '', 0)
        SEARCH_CACHE[cache_key] = res
        return res

    has_facets = bool(quality or size or lang)

    # 2. Microsecond unfiltered slice from RAM pool
    if not has_facets and (pool["complete"] or (offset + max_results) <= len(pool["files"])):
        res = _slice_page(pool["files"], pool["total"], offset, max_results)
        SEARCH_CACHE[cache_key] = res
        return res

    # 3. Microsecond Quality / Size / Language filter in Python RAM (zero MongoDB I/O)
    if pool["complete"]:
        matched = _filter_media_in_ram(pool["files"], quality=quality, size=size, lang=lang, include_caption=use_caption)
        res = _slice_page(matched, len(matched), offset, max_results)
        SEARCH_CACHE[cache_key] = res
        return res

    # 4. Large catalog (>500 base matches): check SUB_POOL_CACHE & complete single-facet parent pools first
    sub_key = (clean_query, file_type or None, quality or None, size or None, lang or None, use_caption)
    sub_pool = SUB_POOL_CACHE.get(sub_key)
    if sub_pool is not None:
        if sub_pool["total"] == 0:
            res = ([], '', 0)
            SEARCH_CACHE[cache_key] = res
            return res
        if sub_pool["complete"] or (offset + max_results) <= len(sub_pool["files"]):
            res = _slice_page(sub_pool["files"], sub_pool["total"], offset, max_results)
            SEARCH_CACHE[cache_key] = res
            return res

    if has_facets:
        parent_keys = [
            (clean_query, file_type or None, quality, None, None, use_caption) if quality else None,
            (clean_query, file_type or None, None, size, None, use_caption) if size else None,
            (clean_query, file_type or None, None, None, lang, use_caption) if lang else None,
        ]
        for pk in parent_keys:
            if not pk or pk == sub_key:
                continue
            parent = SUB_POOL_CACHE.get(pk)
            if parent is not None and parent["complete"]:
                matched = _filter_media_in_ram(parent["files"], quality=quality, size=size, lang=lang, include_caption=use_caption)
                sub_pool = {"files": matched, "total": len(matched), "complete": True, "offset": 0}
                SUB_POOL_CACHE[sub_key] = sub_pool
                res = _slice_page(matched, len(matched), offset, max_results)
                SEARCH_CACHE[cache_key] = res
                return res

    # 5. Deep pagination (>500 offset) or initial large-pool faceted DB query
    if offset < POOL_LIMIT:
        sub_pool = await _fetch_pool_stages(
            col,
            parsed,
            file_type=file_type,
            quality=quality,
            size=size,
            lang=lang,
            use_caption=use_caption,
            limit=POOL_LIMIT,
            skip_offset=0,
        )
        SUB_POOL_CACHE[sub_key] = sub_pool
        res = _slice_page(sub_pool["files"], sub_pool["total"], offset, max_results)
        SEARCH_CACHE[cache_key] = res
        return res

    deep = await _fetch_pool_stages(
        col,
        parsed,
        file_type=file_type,
        quality=quality,
        size=size,
        lang=lang,
        use_caption=use_caption,
        limit=max_results,
        skip_offset=offset,
    )
    res = _slice_page(deep["files"], deep["total"], 0, max_results)
    if res[1] != '':
        res = (res[0], offset + max_results, deep["total"])
    SEARCH_CACHE[cache_key] = res
    return res


async def get_recent_files(limit: int = 10):
    """Fetch latest indexed files sorted newest-first."""
    raw_docs = await Media.collection.find({}, _MEDIA_PROJECTION).sort('$natural', -1).limit(limit).to_list(length=limit)
    return [MediaFile(d) for d in raw_docs]


def _extract_clean_title_stub(file_name: str) -> str:
    """Shorten noisy filename to its core movie title for fuzzy spell-check."""
    stub = re.split(r'\b(19\d{2}|20\d{2}|480p|720p|1080p|2160p|4k|webrip|web|hdrip|bluray|dual|hindi|english|tamil|telugu|s\d{2})\b', file_name, maxsplit=1, flags=re.IGNORECASE)[0]
    stub = " ".join(re.sub(r'[_\-\.\+\(\)\[\]]+', ' ', stub).split()).strip()
    return stub[:50]


async def get_local_spell_suggestions(query: str, limit: int = 3):
    """Fast local DB fuzzy matcher (zero external HTTP calls / zero Google 429 blocks)."""
    q_low = (query or "").lower().strip()
    if len(q_low) < 2:
        return []

    titles = TITLE_CACHE.get('recent')
    if titles is None:
        seen = {}
        cursor = Media.collection.find({}, {'_id': 0, 'file_name': 1}).sort('$natural', -1).limit(1500)
        async for doc in cursor:
            raw = doc.get('file_name') or ''
            stub = _extract_clean_title_stub(raw)
            if len(stub) >= 3:
                low = stub.lower()
                if low not in seen:
                    seen[low] = stub
        titles = seen
        TITLE_CACHE['recent'] = titles

    pool = dict(titles)
    # Add targeted 3-char prefix matches from DB for older catalog titles
    prefix = re.escape(q_low[:3])
    if len(prefix) >= 3:
        cursor = Media.collection.find({'file_name': {'$regex': f'^{prefix}', '$options': 'i'}}, {'_id': 0, 'file_name': 1}).limit(80)
        async for doc in cursor:
            stub = _extract_clean_title_stub(doc.get('file_name') or '')
            if len(stub) >= 3:
                pool.setdefault(stub.lower(), stub)

    matches = difflib.get_close_matches(q_low, list(pool.keys()), n=limit, cutoff=0.52)
    return [pool[m] for m in matches]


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
