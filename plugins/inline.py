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

from database.ia_filterdb import get_search_results
from info import ADMINS, AUTH_CHANNEL, AUTH_USERS, CACHE_TIME, CUSTOM_FILE_CAPTION
from utils import get_bot_setting, get_size, is_maintenance_active, is_subscribed, temp

logger = logging.getLogger(__name__)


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


@Client.on_inline_query()
async def answer(bot, query):
    """Show search results for given inline query"""
    if is_maintenance_active(query.from_user.id if query.from_user else None):
        await query.answer(
            results=[],
            cache_time=0,
            switch_pm_text='🛠️ Bot is under maintenance',
            switch_pm_parameter="start",
        )
        return
    if not await inline_users(query):
        await query.answer(
            results=[],
            cache_time=0,
            switch_pm_text='🔒 Inline search is restricted to admins',
            switch_pm_parameter="start",
        )
        return

    if AUTH_CHANNEL and not await is_subscribed(bot, query):
        await query.answer(
            results=[],
            cache_time=0,
            switch_pm_text='You have to subscribe my channel to use the bot',
            switch_pm_parameter="subscribe",
        )
        return

    effective_cache = 0 if (not get_bot_setting('INLINE_PUBLIC', True) or AUTH_USERS or AUTH_CHANNEL) else CACHE_TIME
    results = []
    if '|' in query.query:
        string, file_type = query.query.split('|', maxsplit=1)
        string = string.strip()
        file_type = file_type.strip().lower()
    else:
        string = query.query.strip()
        file_type = None

    offset = int(query.offset) if query.offset and query.offset.isdigit() else 0
    reply_markup = get_reply_markup(query=string)
    files, next_offset, total = await get_search_results(
        string,
        file_type=file_type,
        max_results=10,
        offset=offset,
    )

    for file in files:
        title = file.file_name
        size = get_size(file.file_size)
        f_caption = file.caption
        if CUSTOM_FILE_CAPTION:
            try:
                f_caption = CUSTOM_FILE_CAPTION.format(
                    file_name='' if title is None else title,
                    file_size='' if size is None else size,
                    file_caption='' if f_caption is None else f_caption,
                )
            except Exception as e:
                logger.exception(e)
        if f_caption is None:
            f_caption = f"{file.file_name}"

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

    if results:
        switch_pm_text = f"{emoji.FILE_FOLDER} Results - {total}"
        if string:
            switch_pm_text += f" for {string}"
        try:
            await query.answer(
                results=results,
                is_personal=True,
                cache_time=effective_cache,
                switch_pm_text=switch_pm_text,
                switch_pm_parameter="start",
                next_offset=str(next_offset),
            )
        except QueryIdInvalid:
            pass
        except DocumentInvalid as e:
            logger.warning(f"DocumentInvalid for inline query '{string}': {e}")
        except Exception as e:
            logger.exception(str(e))
    else:
        switch_pm_text = f'{emoji.CROSS_MARK} No results'
        if string:
            switch_pm_text += f' for "{string}"'

        await query.answer(
            results=[],
            is_personal=True,
            cache_time=effective_cache,
            switch_pm_text=switch_pm_text,
            switch_pm_parameter="okay",
        )


def get_reply_markup(query):
    buttons = [[InlineKeyboardButton('Search again', switch_inline_query_current_chat=query)]]
    return InlineKeyboardMarkup(buttons)
