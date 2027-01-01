import logging
import logging.config

logging.config.fileConfig('logging.conf')
logging.getLogger().setLevel(logging.INFO)
logging.getLogger("pyrogram").setLevel(logging.ERROR)

import asyncio
import html
import time as _time
from datetime import timedelta
from typing import AsyncGenerator, Optional, Union

from aiohttp import web
from pyrogram import Client, __version__, enums

from Script import script
from database.ia_filterdb import Media
from database.users_chats_db import db, ist_now
from info import (
    API_HASH,
    API_ID,
    BOT_TOKEN,
    BOT_VERSION,
    CHANNELS,
    LOG_CHANNEL,
    LOG_STR,
    PORT,
    SESSION,
)
from plugins import web_server
from plugins.admin.automation import start_automation_tasks, stop_automation_tasks
from pyrogram.raw.all import layer
from utils import (
    close_http_session,
    get_bot_setting,
    get_deploy_info,
    load_search_analytics,
    refresh_bot_settings,
    temp,
)


class Bot(Client):

    def __init__(self):
        super().__init__(
            name=SESSION,
            api_id=API_ID,
            api_hash=API_HASH,
            bot_token=BOT_TOKEN,
            workers=50,
            plugins={"root": "plugins"},
            sleep_threshold=5,
        )
        self._report_task: Optional[asyncio.Task] = None

    async def start(self):
        temp.STARTED_AT = _time.monotonic()
        b_users, b_chats = await db.get_banned()
        temp.BANNED_USERS = b_users
        temp.BANNED_CHATS = b_chats
        await super().start()
        await Media.ensure_indexes()
        await db.ensure_indexes()
        await refresh_bot_settings()
        await load_search_analytics()
        me = await self.get_me()
        temp.ME = me.id
        temp.U_NAME = me.username
        temp.B_NAME = me.first_name
        self.username = '@' + me.username
        deploy = get_deploy_info()
        logging.info(f"{me.first_name} with for Pyrogram v{__version__} (Layer {layer}) started on {me.username}.")
        logging.info(LOG_STR)
        now = ist_now()
        formatted_date = now.strftime("%d-%b-%Y")
        time_str = now.strftime("%I:%M:%S %p")
        if LOG_CHANNEL:
            try:
                files_cnt, users_cnt, chats_cnt = await asyncio.gather(
                    Media.collection.count_documents({}),
                    db.total_users_count(),
                    db.total_chat_count(),
                )
                await self.send_message(
                    chat_id=LOG_CHANNEL,
                    text=script.RESTART_TXT.format(
                        bot_name=temp.B_NAME,
                        username=temp.U_NAME,
                        date=formatted_date,
                        time=time_str,
                        version=BOT_VERSION,
                        repo=html.escape(deploy["repo"]),
                        branch=html.escape(deploy["branch"]),
                        commit=html.escape(deploy["commit"]),
                        files=files_cnt,
                        users=users_cnt,
                        chats=chats_cnt,
                        verify="ON" if get_bot_setting('IS_VERIFY') else "OFF",
                        pm_filter="ON" if get_bot_setting('PM_FILTER_ON') else "OFF",
                        caption_filter="ON" if get_bot_setting('USE_CAPTION_FILTER') else "OFF",
                        protect="ON" if get_bot_setting('PROTECT_CONTENT') else "OFF",
                        channels=len(CHANNELS),
                    ),
                    parse_mode=enums.ParseMode.HTML,
                )
            except Exception as e:
                logging.warning(f"Failed to send restart message: {e}")
        app = web.AppRunner(await web_server())
        await app.setup()
        bind_address = "0.0.0.0"
        await web.TCPSite(app, bind_address, PORT).start()
        self._report_task = asyncio.create_task(self.send_report_message())
        start_automation_tasks(self)

    async def send_report_message(self):
        while True:
            now = ist_now()
            target = now.replace(hour=23, minute=59, second=0, microsecond=0)
            if now >= target:
                target += timedelta(days=1)
            wait_seconds = (target - now).total_seconds()
            await asyncio.sleep(wait_seconds)

            if not LOG_CHANNEL:
                continue

            try:
                now = ist_now()
                today = now.date()
                formatted_date_1 = now.strftime("%d-%B-%Y")
                formatted_date_2 = today.strftime("%d %b")
                time_str = now.strftime("%I:%M:%S %p")

                total_users = await db.total_users_count()
                total_chats = await db.total_chat_count()
                today_users = await db.daily_users_count(today)
                today_chats = await db.daily_chats_count(today)

                status = await db.get_bot_status()
                daily_active_users = status['daily_active_users']
                active_users_percentage = status['active_user_percentage']

                k = await self.send_message(
                    chat_id=LOG_CHANNEL,
                    text=script.REPORT_TXT.format(
                        a=formatted_date_1,
                        b=formatted_date_2,
                        c=time_str,
                        d=total_users,
                        e=total_chats,
                        f=today_users,
                        g=today_chats,
                        h=daily_active_users,
                        i=active_users_percentage,
                        j=temp.U_NAME,
                    ),
                )
                try:
                    await k.pin()
                except Exception:
                    pass
            except asyncio.CancelledError:
                raise
            except Exception as e:
                logging.error(f"Failed to send daily report: {e}")

            await asyncio.sleep(60)

    async def stop(self, *args):
        if self._report_task:
            self._report_task.cancel()
        stop_automation_tasks()
        await close_http_session()
        await super().stop()
        logging.info("Bot stopped. Bye.")

    async def iter_messages(
        self,
        chat_id: Union[int, str],
        limit: int,
        offset: int = 0,
    ) -> AsyncGenerator["types.Message", None]:
        """Iterate through message IDs from offset through limit (inclusive)."""
        current = offset
        while current <= limit:
            batch_end = min(limit + 1, current + 200)
            messages = await self.get_messages(chat_id, list(range(current, batch_end)))
            if not isinstance(messages, list):
                messages = [messages]
            for message in messages:
                if message is not None:
                    yield message
            current = batch_end


app = Bot()
app.run()
