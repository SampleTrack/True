import logging

from pyrogram import Client, filters
from pyrogram.types import InlineKeyboardButton, InlineKeyboardMarkup

from info import ADMINS
from utils import get_settings, is_chat_admin, save_group_settings

logger = logging.getLogger(__name__)

SETTING_LABELS = {
    "button": "Single result button",
    "file_secure": "Protected files",
    "spell_check": "Spell suggestions",
    "auto_delete": "Auto-delete results",
    "delete_links": "Delete links",
    "delete_forwards": "Delete forwarded messages",
    "delete_media": "Delete media messages",
}


def settings_keyboard(
    chat_id: int,
    settings: dict,
) -> InlineKeyboardMarkup:
    rows = []

    for key, label in SETTING_LABELS.items():
        enabled = bool(settings.get(key))
        rows.append(
            [
                InlineKeyboardButton(
                    f"{'✅' if enabled else '❌'} {label}",
                    callback_data=f"setting:{chat_id}:{key}",
                )
            ]
        )

    rows.append(
        [InlineKeyboardButton("Close", callback_data="close_result")]
    )
    return InlineKeyboardMarkup(rows)


@Client.on_message(filters.command("settings") & filters.group)
async def settings_command(client, message):
    if not message.from_user:
        return

    if (
        message.from_user.id not in ADMINS
        and not await is_chat_admin(
            client,
            message.chat.id,
            message.from_user.id,
        )
    ):
        return await message.reply_text(
            "Only group admins can change these settings."
        )

    settings = await get_settings(message.chat.id)
    await message.reply_text(
        "<b>Group settings</b>\nTap an option to toggle it.",
        reply_markup=settings_keyboard(
            message.chat.id,
            settings,
        ),
    )


@Client.on_callback_query(filters.regex(r"^setting:"))
async def setting_callback(client, query):
    parts = query.data.split(":", 2)
    if len(parts) != 3:
        return await query.answer(
            "Invalid setting.",
            show_alert=True,
        )

    try:
        chat_id = int(parts[1])
    except ValueError:
        return await query.answer(
            "Invalid group.",
            show_alert=True,
        )

    key = parts[2]
    if key not in SETTING_LABELS:
        return await query.answer(
            "Unknown setting.",
            show_alert=True,
        )

    if (
        query.from_user.id not in ADMINS
        and not await is_chat_admin(
            client,
            chat_id,
            query.from_user.id,
        )
    ):
        return await query.answer(
            "Only group admins can change settings.",
            show_alert=True,
        )

    settings = await get_settings(chat_id)
    new_value = not bool(settings.get(key))
    await save_group_settings(chat_id, key, new_value)

    settings[key] = new_value
    await query.message.edit_reply_markup(
        settings_keyboard(chat_id, settings)
    )
    await query.answer(
        f"{SETTING_LABELS[key]}: {'ON' if new_value else 'OFF'}"
    )