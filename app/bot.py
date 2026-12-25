"""Telegram bot client lifecycle, daily report worker, and HTTP health server."""

from __future__ import annotations

import asyncio
import logging
import sys
from collections import deque
from datetime import timedelta

from aiohttp import web
from pyrogram import Client
from pyrogram import __version__ as pyrogram_version
from pyrogram.raw.all import layer

from app import __version__
from app.config import get_settings
from app.db.client import close_database, ping_database
from app.db.media import count_documents, ensure_media_indexes
from app.db.sessions import ensure_session_indexes
from app.db.users import db
from app.plugins.broadcast import ensure_broadcast_indexes
from app.services.deletion import start_deletion_worker, stop_deletion_worker
from app.services.formatting import day_bounds_utc, get_size, local_now
from app.services.http import close_http_session
from app.state import state
from app.texts import Templates
from app.web import create_web_app

logger = logging.getLogger("bot")
_LOG_BUFFER: deque[str] = deque(maxlen=500)


class _MemoryLogHandler(logging.Handler):
    def emit(self, record: logging.LogRecord) -> None:
        try:
            _LOG_BUFFER.append(self.format(record))
        except Exception:
            pass


def get_recent_logs() -> str:
    return "\n".join(_LOG_BUFFER)


def configure_logging() -> None:
    fmt = logging.Formatter(
        fmt="%(asctime)s | %(levelname)-8s | %(name)s:%(lineno)d | %(message)s",
        datefmt="%Y-%m-%d %H:%M:%S",
    )
    stream_handler = logging.StreamHandler(sys.stdout)
    stream_handler.setFormatter(fmt)

    mem_handler = _MemoryLogHandler()
    mem_handler.setFormatter(fmt)

    root = logging.getLogger()
    root.setLevel(logging.INFO)
    root.handlers.clear()
    root.addHandler(stream_handler)
    root.addHandler(mem_handler)

    logging.getLogger("pyrogram").setLevel(logging.WARNING)
    logging.getLogger("aiohttp.access").setLevel(logging.WARNING)


class Bot(Client):
    def __init__(self) -> None:
        cfg = get_settings()
        super().__init__(
            name=cfg.session,
            api_id=cfg.api_id,
            api_hash=cfg.api_hash,
            bot_token=cfg.bot_token,
            workers=cfg.workers,
            plugins={"root": "app.plugins"},
            sleep_threshold=cfg.sleep_threshold,
        )
        self.report_task: asyncio.Task[None] | None = None

    async def start(self) -> None:
        cfg = get_settings()
        logger.info("Checking MongoDB…")
        await ping_database()

        logger.info("Creating database indexes…")
        await db.ensure_indexes()
        await ensure_media_indexes()
        await ensure_session_indexes()
        await ensure_broadcast_indexes()

        banned_users, banned_chats = await db.get_banned()
        state.banned_users = banned_users
        state.banned_chats = banned_chats
        state.maintenance_mode = await db.get_maintenance()

        await super().start()

        me = await self.get_me()
        state.bot_id = me.id
        state.bot_username = me.username
        state.bot_name = me.first_name

        start_deletion_worker()

        if cfg.daily_report:
            self.report_task = asyncio.create_task(daily_report_worker(self))

        logger.info(
            "%s (@%s) started on Pyrogram %s, layer %s, bot version %s",
            me.first_name,
            me.username,
            pyrogram_version,
            layer,
            __version__,
        )

        try:
            await self.send_message(
                cfg.log_channel,
                "<b>Bot restarted</b>\n"
                f"Version: <code>{__version__}</code>\n"
                f"Maintenance: <code>{state.maintenance_mode}</code>",
            )
        except Exception:
            logger.exception("Could not write the restart log. Check LOG_CHANNEL.")

    async def stop(self, *args) -> None:
        if self.report_task:
            self.report_task.cancel()
            try:
                await self.report_task
            except asyncio.CancelledError:
                pass

        await stop_deletion_worker()

        if self.is_connected:
            await super().stop()

        await close_http_session()
        await close_database()
        logger.info("Bot stopped cleanly")


async def daily_report_worker(client: Bot) -> None:
    cfg = get_settings()
    while True:
        try:
            now = local_now()
            target = now.replace(hour=23, minute=59, second=0, microsecond=0)
            if target <= now:
                target += timedelta(days=1)

            await asyncio.sleep(max(30, (target - now).total_seconds()))

            report_date = local_now().strftime("%Y-%m-%d")
            if not await db.claim_daily_report(report_date):
                continue

            start, end = day_bounds_utc()
            await client.send_message(
                cfg.log_channel,
                Templates.DAILY_REPORT.format(
                    date=report_date,
                    new_users=await db.daily_users_count(start, end),
                    new_groups=await db.daily_chats_count(start, end),
                    total_users=await db.total_users_count(),
                    total_chats=await db.total_chat_count(),
                    total_files=await count_documents(),
                    used=get_size(await db.get_db_size()),
                ),
            )
        except asyncio.CancelledError:
            return
        except Exception:
            logger.exception("Daily report failed")
            await asyncio.sleep(300)


async def run_bot() -> None:
    configure_logging()
    cfg = get_settings()
    bot = Bot()
    runner: web.AppRunner | None = None

    try:
        await bot.start()

        web_app = await create_web_app(bot)
        runner = web.AppRunner(web_app)
        await runner.setup()

        site = web.TCPSite(runner, host="0.0.0.0", port=cfg.port)
        await site.start()

        web_app["ready"] = True
        logger.info("HTTP server listening on port %s", cfg.port)

        await asyncio.Event().wait()
    finally:
        if runner:
            await runner.cleanup()
        await bot.stop()
