from pyrogram import Client, filters

from database.users_chats_db import db
from info import ADMINS
from utils import temp


@Client.on_message(
    filters.command("maintenance")
    & filters.user(ADMINS)
)
async def maintenance_command(client, message):
    if len(message.command) == 1:
        state = "ON" if temp.MAINTENANCE_MODE else "OFF"
        return await message.reply_text(
            f"Maintenance mode is <b>{state}</b>."
        )

    requested = message.command[1].strip().lower()
    if requested not in {"on", "off"}:
        return await message.reply_text(
            "Usage: <code>/maintenance on</code> or "
            "<code>/maintenance off</code>"
        )

    enabled = requested == "on"
    await db.set_maintenance(enabled)
    temp.MAINTENANCE_MODE = enabled

    await message.reply_text(
        f"Maintenance mode turned <b>{requested.upper()}</b>."
    )