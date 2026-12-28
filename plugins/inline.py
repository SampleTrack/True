import html
import logging

from pyrogram import Client, emoji
from pyrogram.errors import BadRequest, QueryIdInvalid
from pyrogram.types import (
    InlineKeyboardButton,
    InlineKeyboardMarkup,
    InlineQuery,
    InlineQueryResultArticle,
    InlineQueryResultCachedAudio,
    InlineQueryResultCachedDocument,
    InlineQueryResultCachedVideo,
    InputTextMessageContent,
)

from database.ia_filterdb import get_search_results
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
    # When INLINE_PUBLIC is True, allow all non-banned users
    if get_bot_setting('INLINE_PUBLIC', True):
        return True
    # When INLINE_PUBLIC is False (Admin Only), restrict to ADMINS and AUTH_USERS
    return uid in ADMINS or (bool(AUTH_USERS) and uid in AUTH_USERS)


def _build_article_fallback(files, reply_markup):
    """Build guaranteed-renderable Article results if cached media fails Telegram validation."""
    articles = []
    for file in files:
        title = (file.file_name or "Untitled")[:200]
        size = get_size(file.file_size or 0)
        safe_title = html.escape(title)
        text = (
            f"<b>📂 {safe_title}</b>\n"
            f"<b>⚙️ Size:</b> <code>{size}</code>\n"
            f"<b>📁 Type:</b> <code>{file.file_type or 'file'}</code>"
        )
        btn = InlineKeyboardMarkup([
            [InlineKeyboardButton("📥 Get File", url=f"https://t.me/{temp.U_NAME}?start=file_{file.file_id}")],
            *reply_markup.inline_keyboard,
        ])
        articles.append(
            InlineQueryResultArticle(
                title=title,
                description=f"Size: {size} • Type: {file.file_type or 'file'}",
                input_message_content=InputTextMessageContent(text),
                reply_markup=btn,
            )
        )
    return articles


async def _answer_safe(query, results, cache_time, switch_pm_text, switch_pm_parameter, next_offset="", fallback_articles=None):
    """Answer inline query safely, falling back to Article list on any BadRequest (e.g. VideoContentTypeInvalid / DocumentInvalid)."""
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
    except BadRequest as e:
        logger.warning(f"Cached inline result rejected ({e}); using Article fallback.")
        if fallback_articles:
            try:
                await query.answer(
                    results=fallback_articles,
                    is_personal=True,
                    cache_time=0,
                    switch_pm_text=safe_text,
                    switch_pm_parameter=switch_pm_parameter,
                    next_offset=str(next_offset),
                )
                return True
            except QueryIdInvalid:
                return True
            except Exception as err:
                logger.warning(f"Article fallback failed: {err}")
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

    effective_cache = 0 if (not string or not get_bot_setting('INLINE_PUBLIC', True) or AUTH_CHANNEL) else CACHE_TIME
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
        if file.file_type == "video" and getattr(file, "mime_type", None) == "video/mp4":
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
        fallback = _build_article_fallback(files, reply_markup)
        await _answer_safe(query, results, effective_cache, switch_pm_text, "start", next_offset, fallback_articles=fallback)
    else:
        switch_pm_text = f'{emoji.CROSS_MARK} No results'
        if string:
            switch_pm_text += f' for "{string}"'
        await _answer_safe(query, [], effective_cache, switch_pm_text, "okay")


def get_reply_markup(query):
    buttons = [[InlineKeyboardButton('Search again', switch_inline_query_current_chat=query or " ")]]
    return InlineKeyboardMarkup(buttons)
