import logging
import secrets
import time
from datetime import UTC, datetime

from pymongo import ASCENDING
from pymongo.errors import DuplicateKeyError
from pyrogram import Client, filters
from pyrogram.errors import (
    FloodWait,
    InputUserDeactivated,
    PeerIdInvalid,
    UserIsBlocked,
)
from pyrogram.types import InlineKeyboardButton, InlineKeyboardMarkup

from database.client import database
from database.index_utils import safe_index
from database.users_chats_db import db
from info import ADMINS

logger = logging.getLogger(__name__)

jobs = database.broadcast_jobs


async def ensure_broadcast_indexes():
    await safe_index(jobs, [("created_at", ASCENDING)], name="broadcast_created_idx")


async def create_job(kind: str, admin_id: int) -> str:
    job_id = secrets.token_urlsafe(6)
    await jobs.insert_one(
        {
            "_id": job_id,
            "kind": kind,
            "admin_id": admin_id,
            "status": "running",
            "cancel_requested": False,
            "created_at": datetime.now(UTC),
        }
    )
    return job_id


async def cancelled(job_id: str) -> bool:
    job = await jobs.find_one(
        {"_id": job_id},
        {"cancel_requested": 1},
    )
    return bool(job and job.get("cancel_requested"))


def cancel_markup(job_id: str) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        [
            [
                InlineKeyboardButton(
                    "Cancel broadcast",
                    callback_data=f"bcancel:{job_id}",
                )
            ]
        ]
    )


async def copy_with_retry(
    source,
    target_id: int,
    *,
    pin: bool = False,
) -> tuple[bool, bool]:
    """Return (sent, pinned)."""
    try:
        sent = await source.copy(target_id)
    except FloodWait as error:
        await source._client.sleep(error.value)
        sent = await source.copy(target_id)

    pinned = False
    if pin:
        try:
            await sent.pin(disable_notification=True)
            pinned = True
        except Exception:
            logger.debug(
                "Could not pin broadcast in %s",
                target_id,
                exc_info=True,
            )

    return True, pinned


async def run_broadcast(
    client,
    message,
    *,
    kind: str,
    pin: bool,
):
    lock_name = f"broadcast:{kind}"
    owner = secrets.token_urlsafe(8)

    try:
        acquired = await db.acquire_lock(
            lock_name,
            owner,
            minutes=30,
        )
    except DuplicateKeyError:
        acquired = False
    except Exception:
        logger.exception("Broadcast lock failure")
        acquired = False

    if not acquired:
        return await message.reply_text(f"A {kind} broadcast is already running.")

    job_id = await create_job(kind, message.from_user.id)
    status = await message.reply_text(
        f"Starting {kind} broadcast…",
        reply_markup=cancel_markup(job_id),
    )

    started = time.monotonic()
    attempted = 0
    sent_count = 0
    failed = 0
    pinned = 0

    if kind == "users":
        cursor = db.get_all_users()
    else:
        cursor = db.get_all_chats()

    try:
        async for record in cursor:
            if await cancelled(job_id):
                await jobs.update_one(
                    {"_id": job_id},
                    {"$set": {"status": "cancelled"}},
                )
                break

            target_id = record.get("id")
            if not target_id:
                continue

            if kind == "users":
                ban = record.get("ban_status") or {}
                if ban.get("is_banned"):
                    continue
            else:
                chat_status = record.get("chat_status") or {}
                if chat_status.get("is_disabled"):
                    continue

            attempted += 1
            try:
                _, pin_success = await copy_with_retry(
                    message.reply_to_message,
                    int(target_id),
                    pin=pin,
                )
                sent_count += 1
                pinned += int(pin_success)
            except (
                UserIsBlocked,
                InputUserDeactivated,
                PeerIdInvalid,
            ):
                failed += 1
                if kind == "users":
                    await db.delete_user(int(target_id))
                else:
                    await db.mark_chat_inactive(int(target_id))
            except Exception:
                failed += 1
                logger.warning(
                    "Broadcast delivery failed for %s",
                    target_id,
                    exc_info=True,
                )

            if attempted % 50 == 0:
                elapsed = int(time.monotonic() - started)
                try:
                    await status.edit_text(
                        f"<b>{kind.title()} broadcast running</b>\n"
                        f"Attempted: <code>{attempted}</code>\n"
                        f"Sent: <code>{sent_count}</code>\n"
                        f"Failed: <code>{failed}</code>\n"
                        f"Elapsed: <code>{elapsed}s</code>",
                        reply_markup=cancel_markup(job_id),
                    )
                except Exception:
                    pass

            await client.sleep(0.05)

        final_job = await jobs.find_one({"_id": job_id})
        final_status = (
            "cancelled"
            if final_job and final_job.get("cancel_requested")
            else "completed"
        )

        await jobs.update_one(
            {"_id": job_id},
            {
                "$set": {
                    "status": final_status,
                    "attempted": attempted,
                    "sent": sent_count,
                    "failed": failed,
                    "pinned": pinned,
                    "finished_at": datetime.now(UTC),
                }
            },
        )

        elapsed = int(time.monotonic() - started)
        text = (
            f"<b>Broadcast {final_status}</b>\n"
            f"Attempted: <code>{attempted}</code>\n"
            f"Sent: <code>{sent_count}</code>\n"
            f"Failed: <code>{failed}</code>\n"
            f"Elapsed: <code>{elapsed}s</code>"
        )
        if pin:
            text += f"\nPinned: <code>{pinned}</code>"

        await status.edit_text(text)
    finally:
        await db.release_lock(lock_name, owner)


@Client.on_message(filters.command("broadcast") & filters.user(ADMINS))
async def user_broadcast(client, message):
    if not message.reply_to_message:
        return await message.reply_text(
            "Reply to a message with <code>/broadcast</code>."
        )
    await run_broadcast(
        client,
        message,
        kind="users",
        pin=False,
    )


@Client.on_message(filters.command("groupbroadcast") & filters.user(ADMINS))
async def group_broadcast(client, message):
    if not message.reply_to_message:
        return await message.reply_text(
            "Reply to a message with <code>/groupbroadcast</code>."
        )
    await run_broadcast(
        client,
        message,
        kind="groups",
        pin=False,
    )


@Client.on_message(filters.command("pinbroadcast") & filters.user(ADMINS))
async def pinned_group_broadcast(client, message):
    if not message.reply_to_message:
        return await message.reply_text(
            "Reply to a message with <code>/pinbroadcast</code>."
        )
    await run_broadcast(
        client,
        message,
        kind="groups",
        pin=True,
    )


@Client.on_callback_query(filters.regex(r"^bcancel:"))
async def cancel_broadcast(client, query):
    if query.from_user.id not in ADMINS:
        return await query.answer(
            "Admins only.",
            show_alert=True,
        )

    job_id = query.data.split(":", 1)[1]
    job = await jobs.find_one({"_id": job_id})

    if not job:
        return await query.answer(
            "Broadcast job not found.",
            show_alert=True,
        )

    if job.get("status") != "running":
        return await query.answer(
            f"Broadcast is already {job.get('status', 'finished')}.",
            show_alert=True,
        )

    await jobs.update_one(
        {"_id": job_id, "status": "running"},
        {"$set": {"cancel_requested": True}},
    )
    await query.answer(
        "Cancellation requested.",
        show_alert=True,
    )
