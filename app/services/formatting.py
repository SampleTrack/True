"""Formatting, escaping, query normalisation, and timezone helpers."""

from __future__ import annotations

import logging
from datetime import UTC, datetime, timedelta
from functools import lru_cache
from html import escape
from typing import Any

import pytz

from app.config import get_settings
from app.db.media import FileDoc
from app.db.media import normalise_query as _normalise_query

logger = logging.getLogger(__name__)


@lru_cache(maxsize=4)
def _tz(name: str):
    return pytz.timezone(name)


def get_timezone():
    return _tz(get_settings().timezone)


def local_now() -> datetime:
    return datetime.now(get_timezone())


def day_bounds_utc(local_day: datetime | None = None) -> tuple[datetime, datetime]:
    """Start and end of a local calendar day, expressed in UTC."""
    tz = get_timezone()
    day = local_day or datetime.now(tz)
    start_local = tz.localize(datetime.combine(day.date(), datetime.min.time()))
    start_utc = start_local.astimezone(UTC)
    return start_utc, start_utc + timedelta(days=1)


def esc(value: Any) -> str:
    """Escape text before inserting into HTML-parsed Telegram messages."""
    return escape(str(value if value is not None else ""), quote=False)


def get_size(size: Any) -> str:
    units = ["B", "KB", "MB", "GB", "TB", "PB"]
    try:
        numeric = float(size or 0)
    except (TypeError, ValueError):
        return "0.00 B"
    index = 0
    while numeric >= 1024 and index < len(units) - 1:
        numeric /= 1024
        index += 1
    return f"{numeric:.2f} {units[index]}"


def truncate(value: str, limit: int) -> str:
    value = value or ""
    return value if len(value) <= limit else value[: limit - 1] + "…"


def button_label(file_name: str, size: str, limit: int = 55) -> str:
    prefix = f"[{size}] " if size else ""
    return prefix + truncate(file_name or "Unknown", max(1, limit - len(prefix)))


def normalise_query(value: str | None, *, max_length: int | None = None) -> str:
    limit = max_length if max_length is not None else 100
    return _normalise_query(value, max_length=limit)


def format_file_caption(template: str, file: FileDoc) -> str:
    """Escape values first so '<' or '&' in filenames never break HTML parsing."""
    try:
        caption = template.format(
            file_name=esc(file.file_name),
            file_size=esc(get_size(file.file_size)),
            file_caption=esc(file.caption or ""),
        )
    except (KeyError, IndexError, ValueError):
        logger.warning("Bad caption template, falling back to file name")
        caption = f"<code>{esc(file.file_name)}</code>"
    return truncate(caption, 1024)


def default_caption(file: FileDoc) -> str:
    template = get_settings().custom_file_caption or "{file_name}"
    return format_file_caption(template, file)
