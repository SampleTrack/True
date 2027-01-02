import html
import logging

from pyrogram import Client, enums
from pyrogram.errors import QueryIdInvalid
from pyrogram.types import (
    InlineKeyboardButton,
    InlineKeyboardMarkup,
    InlineQuery,
    InlineQueryResultArticle,
    InputTextMessageContent,
)

from database.ia_filterdb import get_search_results
from info import ADMINS, AUTH_CHANNEL, AUTH_USERS, CACHE_TIME, PROTECT_CONTENT
from utils import (
    extract_media_badges,
    format_tag_first_button_label,
    get_bot_setting,
    get_size,
    is_maintenance_active,
    is_subscribed,
    record_search_term,
    temp,
)

logger = logging.getLogger(__name__)


def _safe_pm_text(text: str, limit: int = 60) -> str:
    return text if len(text) <= limit else text[: limit - 3] + "..."


async def inline_users(query: InlineQuery):
    if not query.from_user:
        return False
    uid = query.from_user.id
    if uid in temp.BANNED_USERS:
        return False
    if get_bot_setting('INLINE_PUBLIC', True):
        return True
    return uid in ADMINS or (bool(AUTH_USERS) and uid in AUTH_USERS)


def _build_article_results(files, reply_markup, protect_content: bool = False):
    pre = "filep" if protect_content else "file"
    articles = []
    for file in files:
        raw_name = " ".join(str(file.file_name or "Untitled").split())
        size = get_size(file.file_size or 0)
        badges = extract_media_badges(raw_name, getattr(file, "file_type", None))

        desc_parts = [f"💾 {size}"]
        if badges["quality"]:
            desc_parts.append(f"🎞 {badges['quality']}")
        if badges["lang_full"]:
            desc_parts.append(f"🌐 {badges['lang_full']}")
        desc_parts.append(f"📦 {badges['ext']}")

        picker_title = format_tag_first_button_label(
            raw_name,
            file.file_size or 0,
            getattr(file, "file_type", None),
            max_len=96,
        )

        meta_chips = [f"💾 <b>Size:</b> <code>{size}</code>"]
        if badges["quality"]:
            meta_chips.append(f"🎞 <b>Quality:</b> <code>{badges['quality']}</code>")
        if badges["lang_full"]:
            meta_chips.append(f"🌐 <b>Lang:</b> <code>{badges['lang_full']}</code>")
        meta_chips.append(f"📦 <b>Type:</b> <code>{badges['ext']}</code>")

        card_text = (
            f"<b>🎬 {html.escape(raw_name[:200])}</b>\n\n"
            f"<blockquote>{' · '.join(meta_chips)}</blockquote>\n\n"
            "<i>Tap below to open this file in our official channel.</i>"
        )
        btn = InlineKeyboardMarkup([
            [InlineKeyboardButton("📂 Get File in Channel", url=f"https://t.me/{temp.U_NAME}?start={pre}_{file.file_id}")],
            *reply_markup.inline_keyboard,
        ])
        articles.append(
            InlineQueryResultArticle(
                title=picker_title,
                description=" · ".join(desc_parts),
                input_message_content=InputTextMessageContent(
                    card_text,
                    parse_mode=enums.ParseMode.HTML,
                    disable_web_page_preview=True,
                ),
                reply_markup=btn,
            )
        )
    return articles


async def _answer_safe(query, results, cache_time, switch_pm_text, switch_pm_parameter, next_offset=""):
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
    except Exception as e:
        logger.warning(f"Inline answer failed: {e}")
        return False


@Client.on_inline_query()
async def answer(bot, query):
    """Show strict Article search cards that funnel all file clicks through Force-Sub + FILE_CHANNEL."""
    if is_maintenance_active(query.from_user.id if query.from_user else None):
        return await _answer_safe(query, [], 0, "🛠️ Bot is under maintenance", "start")

    if not await inline_users(query):
        return await _answer_safe(query, [], 0, "🔒 Inline search is restricted to admins", "start")

    if AUTH_CHANNEL and not await is_subscribed(bot, query):
        return await _answer_safe(query, [], 0, "🔒 Join channel to unlock inline search", "subscribe")

    if '|' in query.query:
        raw_string, raw_type = query.query.split('|', maxsplit=1)
        string = raw_string.strip()
        file_type = raw_type.strip().lower() or None
    else:
        string = query.query.strip()
        file_type = None

    if len(string) == 1:
        return await _answer_safe(query, [], 0, "Type at least 2 characters to search...", "start")

    effective_cache = 0 if (not string or not get_bot_setting('INLINE_PUBLIC', True) or AUTH_CHANNEL) else CACHE_TIME
    offset = int(query.offset) if query.offset and query.offset.isdigit() else 0
    reply_markup = get_reply_markup(query=string)
    if string and offset == 0:
        record_search_term(string)

    files, next_offset, total = await get_search_results(
        string,
        file_type=file_type,
        max_results=10,
        offset=offset,
    )

    protect = bool(get_bot_setting('PROTECT_CONTENT', PROTECT_CONTENT))
    results = _build_article_results(files, reply_markup, protect_content=protect)

    logger.info(f"Inline query={string!r} offset={offset} total={total} results={len(results)}")
    if results:
        switch_pm_text = f"📂 {total:,} results" + (f" · {string}" if string else "")
        await _answer_safe(query, results, effective_cache, switch_pm_text, "start", next_offset)
    else:
        switch_pm_text = f"✕ No results" + (f' for "{string}"' if string else "")
        await _answer_safe(query, [], effective_cache, switch_pm_text, "okay")


def get_reply_markup(query):
    return InlineKeyboardMarkup([[InlineKeyboardButton('🔍 Search Again', switch_inline_query_current_chat=query or " ")]])
