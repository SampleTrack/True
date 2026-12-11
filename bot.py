import asyncio
import logging
import sys
from datetime import timedelta

from aiohttp import web
from pyrogram import Client, __version__ as pyrogram_version
from pyrogram.raw.all import layer

from database.client import close_database, ping_database
from database.ia_filterdb import count_documents, ensure_media_indexes
from database.session_db import ensure_session_indexes
from database.users_chats_db import db
from info import (
    API_HASH,
    API_ID,
    BOT_TOKEN,
    BOT_VERSION,
    DAILY_REPORT,
    LOG_CHANNEL,
    PORT,
    SESSION,
    SLEEP_THRESHOLD,
    WORKERS,
)
from plugins import web_server
from plugins.broadcast import ensure_broadcast_indexes
from Script import script
from utils import (
    close_http_session,
    day_bounds_utc,
    get_size,
    local_now,
    start_background_workers,
    stop_background_workers,
    temp,
)

logging.basicConfig(
    level=logging.INFO,
    stream=sys.stdout,
    format="%(asctime)s | %(levelname)-8s | %(name)s:%(lineno)d | %(message)s",
    datefmt="%Y-%m-%d %H:%M:%S",
)
logging.getLogger("pyrogram").setLevel(logging.WARNING)
logging.getLogger("aiohttp.access").setLevel(logging.WARNING)
logger = logging.getLogger("bot")


class Bot(Client):
    def __init__(self) -> None:
        super().__init__(
            name=SESSION,
            api_id=API_ID,
            api_hash=API_HASH,
            bot_token=BOT_TOKEN,
            workers=WORKERS,
            plugins={"root": "plugins"},
            sleep_threshold=SLEEP_THRESHOLD,
        )
        self.report_task: asyncio.Task | None = None

    async def start(self) -> None:
        logger.info("Checking MongoDB…")
        await ping_database()

        logger.info("Creating database indexes…")
        await db.ensure_indexes()
        await ensure_media_indexes()
        await ensure_session_indexes()
        await ensure_broadcast_indexes()

        banned_users, banned_chats = await db.get_banned()
        temp.BANNED_USERS = banned_users
        temp.BANNED_CHATS = banned_chats
        temp.MAINTENANCE_MODE = await db.get_maintenance()

        await super().start()

        me = await self.get_me()
        temp.ME = me.id
        temp.U_NAME = me.username
        temp.B_NAME = me.first_name

        start_background_workers()

        if DAILY_REPORT:
            self.report_task = asyncio.create_task(
                daily_report_worker(self)
            )

        logger.info(
            "%s (@%s) started on Pyrogram %s, layer %s, bot version %s",
            me.first_name,
            me.username,
            pyrogram_version,
            layer,
            BOT_VERSION,
        )

        try:
            await self.send_message(
                LOG_CHANNEL,
                "<b>Bot restarted</b>\n"
                f"Version: <code>{BOT_VERSION}</code>\n"
                f"Maintenance: <code>{temp.MAINTENANCE_MODE}</code>",
            )
        except Exception:
            logger.exception(
                "Could not write the restart log. Check LOG_CHANNEL."
            )

    async def stop(self, *args) -> None:
        if self.report_task:
            self.report_task.cancel()
            try:
                await self.report_task
            except asyncio.CancelledError:
                pass

        await stop_background_workers()

        if self.is_connected:
            await super().stop()

        await close_http_session()
        await close_database()
        logger.info("Bot stopped cleanly")


async def daily_report_worker(client: Bot) -> None:
    while True:
        try:
            now = local_now()
            target = now.replace(
                hour=23,
                minute=59,
                second=0,
                microsecond=0,
            )
            if target <= now:
                target += timedelta(days=1)

            await asyncio.sleep(
                max(30, (target - now).total_seconds())
            )

            report_date = local_now().strftime("%Y-%m-%d")
            if not await db.claim_daily_report(report_date):
                continue

            start, end = day_bounds_utc()
            await client.send_message(
                LOG_CHANNEL,
                script.DAILY_REPORT.format(
                    date=report_date,
                    new_users=await db.daily_users_count(
                        start,
                        end,
                    ),
                    new_groups=await db.daily_chats_count(
                        start,
                        end,
                    ),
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


async def main() -> None:
    bot = Bot()
    runner = None

    try:
        await bot.start()

        web_app = await web_server(bot)
        runner = web.AppRunner(web_app)
        await runner.setup()

        site = web.TCPSite(
            runner,
            host="0.0.0.0",
            port=PORT,
        )
        await site.start()

        web_app["ready"] = True
        logger.info("HTTP server listening on port %s", PORT)

        await asyncio.Event().wait()
    finally:
        if runner:
            await runner.cleanup()
        await bot.stop()


if __name__ == "__main__":
    try:
        asyncio.run(main())
    except KeyboardInterrupt:
        logger.info("Shutdown requested")