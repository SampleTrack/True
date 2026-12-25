"""Shared aiohttp ClientSession lifecycle."""

from __future__ import annotations

import aiohttp

from app import __version__

_http_session: aiohttp.ClientSession | None = None


async def get_http_session() -> aiohttp.ClientSession:
    global _http_session
    if _http_session is None or _http_session.closed:
        _http_session = aiohttp.ClientSession(
            timeout=aiohttp.ClientTimeout(total=12),
            headers={"User-Agent": f"TrueBot/{__version__} (+https://t.me)"},
        )
    return _http_session


async def close_http_session() -> None:
    global _http_session
    if _http_session and not _http_session.closed:
        await _http_session.close()
    _http_session = None
