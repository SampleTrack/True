import os

from pyrogram import Client, enums, filters
from pyrogram.errors import MessageNotModified
from pyrogram.types import InlineKeyboardButton, InlineKeyboardMarkup

from database.ia_filterdb import (
    delete_media_category,
    get_media_audit_stats,
    get_media_sample,
)
from database.users_chats_db import db
from info import ADMINS
from utils import STATS_CACHE, get_size

CATEGORY_LABELS = {
    'corrupt': 'Corrupt Media',
    'bad_name': 'Bad / Unsearchable Names',
    'duplicates': 'Duplicate Media',
    'lt_100mb': 'Below 100 MB',
    'audio': 'Audio Files',
    'non_video': 'Non-MP4 / Non-Mobile Videos (.mkv, .mov, .webm, audio, etc.)',
    'ug_corrupt': 'Corrupt & Duplicate Users/Groups',
    'all_junk': 'All Junk (Corrupt + Bad Names + Duplicates + Non-MP4/Non-Mobile + Corrupt Users/Groups)',
}


def _fmt_bucket(b):
    return f"{b.get('count', 0):,} ({get_size(b.get('size', 0))})"


async def _build_report():
    m = await get_media_audit_stats()
    ug = await db.get_user_group_audit_stats()
    b = m['buckets']
    ug_total = ug['corrupt_users'] + ug['dup_users'] + ug['corrupt_groups'] + ug['dup_groups']
    nv_count = m.get('non_video_count', 0)
    nv_size = m.get('non_video_size', 0)
    all_junk_total = m['corrupt_count'] + m['bad_name_count'] + m['duplicate_count'] + nv_count + ug_total

    text = (
        "<b>🧹 Database Clean &amp; Size Report</b>\n\n"
        f"<b>📦 Total Media:</b> <code>{m['total_count']:,}</code> ({get_size(m['total_size'])})\n\n"
        "<b>📊 Media by Size:</b>\n"
        f"• <code>&lt; 100 MB</code> : {_fmt_bucket(b['lt_100mb'])}\n"
        f"• <code>100–250 MB</code> : {_fmt_bucket(b['100_250mb'])}\n"
        f"• <code>250–500 MB</code> : {_fmt_bucket(b['250_500mb'])}\n"
        f"• <code>500–750 MB</code> : {_fmt_bucket(b['500_750mb'])}\n"
        f"• <code>750 MB–1 GB</code> : {_fmt_bucket(b['750_1gb'])}\n"
        f"• <code>1–2 GB</code> : {_fmt_bucket(b['1_2gb'])}\n"
        f"• <code>2 GB+</code> : {_fmt_bucket(b['2gb_plus'])}\n\n"
        "<b>⚠️ Cleanable Items:</b>\n"
        f"• Corrupt Media : <code>{m['corrupt_count']:,}</code>\n"
        f"• Bad / Unsearchable Names : <code>{m['bad_name_count']:,}</code>\n"
        f"• Duplicate Media : <code>{m['duplicate_count']:,}</code>\n"
        f"• Non-Videos + .mov/.webm : <code>{nv_count:,}</code> ({get_size(nv_size)})\n"
        f"• Below 100 MB : <code>{b['lt_100mb']['count']:,}</code>\n"
        f"• Audio Files : <code>{m['audio_count']:,}</code> ({get_size(m['audio_size'])})\n"
        f"• Corrupt Users / Dup Users : <code>{ug['corrupt_users']:,}</code> / <code>{ug['dup_users']:,}</code>\n"
        f"• Corrupt Groups / Dup Groups : <code>{ug['corrupt_groups']:,}</code> / <code>{ug['dup_groups']:,}</code>\n"
    )

    buttons = [
        [InlineKeyboardButton(f"🧹 Clean All Junk ({all_junk_total:,})", callback_data="dbclean#ask#all_junk")],
        [
            InlineKeyboardButton(f"🗑 Corrupt ({m['corrupt_count']})", callback_data="dbclean#ask#corrupt"),
            InlineKeyboardButton(f"🗑 Bad Names ({m['bad_name_count']})", callback_data="dbclean#ask#bad_name"),
        ],
        [
            InlineKeyboardButton(f"🗑 Duplicates ({m['duplicate_count']})", callback_data="dbclean#ask#duplicates"),
            InlineKeyboardButton(f"🗑 Non-Vid/.mov ({nv_count})", callback_data="dbclean#ask#non_video"),
        ],
        [
            InlineKeyboardButton(f"🗑 <100MB ({b['lt_100mb']['count']})", callback_data="dbclean#ask#lt_100mb"),
            InlineKeyboardButton(f"🗑 Audio ({m['audio_count']})", callback_data="dbclean#ask#audio"),
        ],
        [
            InlineKeyboardButton(f"🗑 Users/Groups ({ug_total})", callback_data="dbclean#ask#ug_corrupt"),
            InlineKeyboardButton("📄 Preview Non-Vid", callback_data="dbclean#preview#non_video"),
        ],
        [
            InlineKeyboardButton("📄 Preview Bad Names", callback_data="dbclean#preview#bad_name"),
            InlineKeyboardButton("📄 Preview <100MB", callback_data="dbclean#preview#lt_100mb"),
        ],
        [
            InlineKeyboardButton("🔇 No-Audio (50)", callback_data="noaudio#scan50#0"),
            InlineKeyboardButton("🌙 Overnight No-Audio", callback_data="noaudio#overnight#0"),
        ],
        [
            InlineKeyboardButton("🔄 Refresh", callback_data="dbclean#refresh#all"),
            InlineKeyboardButton("❌ Close", callback_data="dbclean#close#all"),
        ],
    ]
    return text, InlineKeyboardMarkup(buttons)


@Client.on_message(filters.command('dbclean') & filters.user(ADMINS))
async def dbclean_command(client, message):
    sts = await message.reply("🔍 Scanning database...")
    text, markup = await _build_report()
    await sts.edit_text(text, parse_mode=enums.ParseMode.HTML, reply_markup=markup)


@Client.on_callback_query(filters.regex(r"^dbclean#") & filters.user(ADMINS))
async def dbclean_callback(client, query):
    parts = query.data.split("#", 2)
    if len(parts) != 3:
        return await query.answer()
    _, action, target = parts

    if action == "close":
        await query.message.delete()
        return await query.answer()

    if action == "refresh":
        text, markup = await _build_report()
        try:
            await query.message.edit_text(text, parse_mode=enums.ParseMode.HTML, reply_markup=markup)
        except MessageNotModified:
            pass
        return await query.answer("Refreshed!")

    if action == "preview":
        await query.answer("Generating preview...")
        docs = await get_media_sample(target, limit=200)
        if not docs:
            return await query.answer("No matching files found.", show_alert=True)
        path = f"dbclean_{target}_sample.txt"
        try:
            with open(path, "w", encoding="utf-8") as f:
                f.write(f"Sample ({len(docs)} items) for: {CATEGORY_LABELS.get(target, target)}\n\n")
                for idx, d in enumerate(docs, 1):
                    f.write(f"{idx}. [{d.get('file_type', '?')}] {d.get('file_name', 'None')} ({get_size(d.get('file_size') or 0)})\n")
            await query.message.reply_document(path, caption=f"Preview: {CATEGORY_LABELS.get(target, target)} (up to 200 items)")
        finally:
            if os.path.exists(path):
                os.remove(path)
        return

    if action == "ask":
        label = CATEGORY_LABELS.get(target, target)
        confirm_markup = InlineKeyboardMarkup([
            [
                InlineKeyboardButton("✅ Confirm Delete", callback_data=f"dbclean#confirm#{target}"),
                InlineKeyboardButton("⬅️ Back", callback_data="dbclean#refresh#all"),
            ]
        ])
        await query.message.edit_text(
            f"⚠️ <b>Confirm Deletion</b>\n\nAre you sure you want to permanently delete <b>{label}</b> from MongoDB?",
            parse_mode=enums.ParseMode.HTML,
            reply_markup=confirm_markup,
        )
        return await query.answer()

    if action == "confirm":
        await query.answer("Cleaning database...")
        await query.message.edit_text("🧹 Cleaning in progress, please wait...")
        if target == "all_junk":
            c_del = await delete_media_category("corrupt")
            b_del = await delete_media_category("bad_name")
            d_del = await delete_media_category("duplicates")
            nv_del = await delete_media_category("non_video")
            ug_res = await db.clean_corrupt_users_groups()
            STATS_CACHE.clear()
            ug_del = sum(ug_res.values())
            summary = (
                f"✅ <b>Cleaned All Junk</b>\n"
                f"• Corrupt Media: <code>{c_del:,}</code>\n"
                f"• Bad Names: <code>{b_del:,}</code>\n"
                f"• Duplicate Media: <code>{d_del:,}</code>\n"
                f"• Non-Videos/.mov/.webm: <code>{nv_del:,}</code>\n"
                f"• Corrupt/Dup Users &amp; Groups: <code>{ug_del:,}</code>\n\n"
            )
        elif target == "ug_corrupt":
            res = await db.clean_corrupt_users_groups()
            STATS_CACHE.clear()
            summary = (
                f"✅ <b>Cleaned Users &amp; Groups</b>\n"
                f"• Corrupt Users: <code>{res['corrupt_users_deleted']}</code>\n"
                f"• Duplicate Users: <code>{res['dup_users_deleted']}</code>\n"
                f"• Corrupt Groups: <code>{res['corrupt_groups_deleted']}</code>\n"
                f"• Duplicate Groups: <code>{res['dup_groups_deleted']}</code>\n\n"
            )
        else:
            deleted = await delete_media_category(target)
            label = CATEGORY_LABELS.get(target, target)
            summary = f"✅ Deleted <code>{deleted:,}</code> items from <b>{label}</b>.\n\n"

        text, markup = await _build_report()
        await query.message.edit_text(summary + text, parse_mode=enums.ParseMode.HTML, reply_markup=markup)
