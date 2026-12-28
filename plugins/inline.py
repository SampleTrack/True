import logging

from pyrogram import Client, emoji
from pyrogram.errors.exceptions.bad_request_400 import DocumentInvalid, QueryIdInvalid
from pyrogram.types import (
    InlineKeyboardButton,
    InlineKeyboardMarkup,
    InlineQuery,
    InlineQueryResultCachedAudio,
    InlineQueryResultCachedDocument,
    InlineQueryResultCachedVideo,
)

from database.ia_filterdb import Media, get_search_results, invalidate_media_cache
from info import ADMINS, AUTH_CHANNEL, AUTH_USERS, CACHE_TIME, CUSTOM_FILE_CAPTION
from utils import get_bot_setting, get_size, is_maintenance_active, is_subscribed, temp

logger = logging.getLogger(__name__)


def _safe_pm_text(text: str, limit: int = 60) -> str:
    return text if len(text) <= limit else text[: limit - 3] + "..."


async def inline_users(query: InlineQuery):
    if not query.from_user:
        return False
    uid = query.from_user.id
    if uid in temp.BANNED_USERS:
        return False
    if not get_bot_setting('INLINE_PUBLIC', True):
        return uid in ADMINS or (AUTH_USERS and uid in AUTH_USERS)
    if AUTH_USERS:
        return uid in AUTH_USERS
    return True


async def _answer_safe(query, results, cache_time, switch_pm_text, switch_pm_parameter, next_offset=""):
    """Answer inline query safely, isolating any bad file_id on DocumentInvalid."""
    safe_text = _safe_pm_text(switch_pm_text)
    try:
        await query.answer(
            results=results,
            is_personal=True,
            cache_time=cache_time,
            switch_pm_text=safe_text,
            switch_pm_parameter=switch_pm_parameter,
            next_offset=str(next_offset) if results else "",
        )
        return True
    except QueryIdInvalid:
        return True
    except DocumentInvalid:
        if not results:
            return False
        # Isolate valid items so 1 dead file_id never breaks the other results
        valid_results = []
        bad_ids = []
        for item in results:
            fid = getattr(item, 'document_file_id', None) or getattr(item, 'video_file_id', None) or getattr(item, 'audio_file_id', None)
            try:
                await query.answer(
                    results=[item],
                    is_personal=True,
                    cache_time=0,
                    switch_pm_text=safe_text,
                    switch_pm_parameter=switch_pm_parameter,
                )
                # Can't answer the same inline query twice once answered, so stop after first working item
                valid_results.append(item)
                break
            except DocumentInvalid:
                if fid:
                    bad_ids.append(fid)
            except QueryIdInvalid:
                break

        if bad_ids:
            logger.warning(f"Removing {len(bad_ids)} invalid inline file_id(s) from DB: {bad_ids}")
            try:
                await Media.collection.delete_many({'_id': {'$in': bad_ids}})
                invalidate_media_cache()
            except Exception as e:
                logger.warning(f"Failed to delete invalid file_ids: {e}")

        if not valid_results:
            try:
                await query.answer(
                    results=[],
                    is_personal=True,
                    cache_time=0,
                    switch_pm_text="Some files are unavailable, try again",
                    switch_pm_parameter="okay",
                )
            except QueryIdInvalid:
                pass
        return False
    except Exception as e:
        logger.exception(str(e))
        return False


@Client.on_inline_query()
async def answer(bot, query):
    """Show search results for given inline query"""
    if is_maintenance_active(query.from_user.id if query.from_user else None):
        try:
            await query.answer(
                results=[],
                cache_time=0,
                switch_pm_text='🛠️ Bot is under maintenance',
                switch_pm_parameter="start",
            )
        except QueryIdInvalid:
            pass
        return

    if not await inline_users(query):
        try:
            await query.answer(
                results=[],
                cache_time=0,
                switch_pm_text='🔒 Inline search is restricted to admins',
                switch_pm_parameter="start",
            )
        except QueryIdInvalid:
            pass
        return

    if AUTH_CHANNEL and not await is_subscribed(bot, query):
        try:
            await query.answer(
                results=[],
                cache_time=0,
                switch_pm_text='Join our channel to use inline search',
                switch_pm_parameter="subscribe",
            )
        except QueryIdInvalid:
            pass
        return

    if '|' in query.query:
        string, file_type = query.query.split('|', maxsplit=1)
        string = string.strip()
        file_type = file_type.strip().lower()
    else:
        string = query.query.strip()
        file_type = None

    # Avoid slow 1-character scans while user is still typing
    if len(string) == 1:
        try:
            await query.answer(
                results=[],
                is_personal=True,
                cache_time=0,
                switch_pm_text='Type at least 2 characters to search...',
                switch_pm_parameter="start",
            )
        except QueryIdInvalid:
            pass
        return

    effective_cache = 0 if (not string or not get_bot_setting('INLINE_PUBLIC', True) or AUTH_USERS or AUTH_CHANNEL) else CACHE_TIME
    offset = int(query.offset) if query.offset and query.offset.isdigit() else 0
    reply_markup = get_reply_markup(query=string)
    files, next_offset, total = await get_search_results(
        string,
        file_type=file_type,
        max_results=10,
        offset=offset,
    )

    results = []
    for file in files:
        title = (file.file_name or "Untitled")[:200]
        size = get_size(file.file_size or 0)
        f_caption = file.caption
        if CUSTOM_FILE_CAPTION:
            try:
                f_caption = CUSTOM_FILE_CAPTION.format(
                    file_name=title,
                    file_size=size,
                    file_caption='' if f_caption is None else f_caption,
                )
            except Exception as e:
                logger.exception(e)
        if f_caption is None:
            f_caption = title
        f_caption = str(f_caption)[:1020]

        desc = f'Size: {size}\nType: {file.file_type}'
        if file.file_type == "video":
            results.append(
                InlineQueryResultCachedVideo(
                    video_file_id=file.file_id,
                    title=title,
                    caption=f_caption,
                    description=desc,
                    reply_markup=reply_markup,
                )
            )
        elif file.file_type == "audio":
            results.append(
                InlineQueryResultCachedAudio(
                    audio_file_id=file.file_id,
                    caption=f_caption,
                    reply_markup=reply_markup,
                )
            )
        else:
            results.append(
                InlineQueryResultCachedDocument(
                    title=title,
                    document_file_id=file.file_id,
                    caption=f_caption,
                    description=desc,
                    reply_markup=reply_markup,
                )
            )

    logger.info(f"Inline query={string!r} offset={offset} total={total} results={len(results)}")
    if results:
        switch_pm_text = f"{emoji.FILE_FOLDER} Results - {total}"
        if string:
            switch_pm_text += f" for {string}"
        await _answer_safe(query, results, effective_cache, switch_pm_text, "start", next_offset)
    else:
        switch_pm_text = f'{emoji.CROSS_MARK} No results'
        if string:
            switch_pm_text += f' for "{string}"'
        await _answer_safe(query, [], effective_cache, switch_pm_text, "okay")


def get_reply_markup(query):
    buttons = [[InlineKeyboardButton('Search again', switch_inline_query_current_chat=query or " ")]]
    return InlineKeyboardMarkup(buttons)
