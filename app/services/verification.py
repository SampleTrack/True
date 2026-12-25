"""User verification and shortlink generation."""

from __future__ import annotations

import logging
from datetime import UTC, datetime, timedelta
from typing import Any
from urllib.parse import urlparse

from pyrogram.types import InlineKeyboardButton

from app.config import get_settings
from app.db.sessions import create_verify_token
from app.db.users import db
from app.services.formatting import get_timezone
from app.services.http import get_http_session
from app.state import state

logger = logging.getLogger(__name__)


async def check_verification(user_id: int) -> bool:
    cfg = get_settings()
    if not cfg.is_verify or user_id in cfg.admins:
        return True
    return await db.is_verified(user_id)


async def mark_verified(client: Any, user_id: int) -> datetime:
    cfg = get_settings()
    until = datetime.now(UTC) + timedelta(hours=cfg.verify_hours)
    await db.set_verified(user_id, until)
    try:
        local = until.astimezone(get_timezone())
        await client.send_message(
            cfg.log_channel,
            f"#Verified\nUser: <code>{user_id}</code>\n"
            f"Valid until: {local.strftime('%d-%m-%Y %I:%M %p')}",
        )
    except Exception:
        logger.exception("Verification log failed")
    return until


async def build_verify_buttons(
    user_id: int, payload: str | None
) -> list[list[InlineKeyboardButton]]:
    cfg = get_settings()
    token = await create_verify_token(user_id, payload)
    deep_link = f"https://t.me/{state.bot_username}?start=vf_{token}"
    short = await shorten_link(deep_link)
    row = [InlineKeyboardButton("✅ Verify", url=short)]
    if cfg.how_to_verify:
        row.append(InlineKeyboardButton("❓ How to verify", url=cfg.how_to_verify))
    return [row]


async def shorten_link(link: str, *, second: bool = False) -> str:
    """Shorten a URL using verified HTTPS and an explicit host allowlist."""
    cfg = get_settings()
    api = cfg.verify2_api if second else cfg.shortlink_api
    raw_host = (cfg.verify2_url if second else cfg.shortlink_url).strip().lower()
    if not api or not raw_host:
        return link

    host = (
        urlparse(raw_host if "://" in raw_host else f"https://{raw_host}").netloc or raw_host
    )
    if cfg.allowed_shortener_hosts and host not in cfg.allowed_shortener_hosts:
        logger.error("Shortener host %s is not in ALLOWED_SHORTENER_HOSTS", host)
        return link

    session = await get_http_session()
    try:
        if host == "api.shareus.in":
            url = f"https://{host}/shortLink"
            params = {"token": api, "format": "json", "link": link}
            key = "shortlink"
        else:
            url = f"https://{host}/api"
            params = {"api": api, "url": link}
            key = "shortenedUrl"

        async with session.get(url, params=params, raise_for_status=True) as response:
            data = await response.json(content_type=None)

        if isinstance(data, dict) and str(data.get("status", "")).lower() == "success":
            return data.get(key) or link
        logger.error("Shortener rejected the request: %s", data)
    except Exception:
        logger.exception("Shortener request failed for host %s", host)
    return link
