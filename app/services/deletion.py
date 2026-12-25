"""Heap-based background message deletion worker."""

from __future__ import annotations

import asyncio
import heapq
import itertools
import logging
import time
from typing import Any

from pyrogram.errors import (
    ChannelPrivate,
    FloodWait,
    MessageDeleteForbidden,
    MessageIdInvalid,
)

logger = logging.getLogger(__name__)

_delete_heap: list[tuple[float, int, Any]] = []
_delete_counter = itertools.count()
_delete_event: asyncio.Event | None = None
_worker_task: asyncio.Task[None] | None = None


def _get_event() -> asyncio.Event:
    global _delete_event
    if _delete_event is None:
        _delete_event = asyncio.Event()
    return _delete_event


async def safe_delete(message: Any) -> None:
    if message is None:
        return
    try:
        await message.delete()
    except FloodWait as error:
        await asyncio.sleep(error.value)
        try:
            await message.delete()
        except Exception:
            logger.debug("Retry delete failed", exc_info=True)
    except (MessageDeleteForbidden, MessageIdInvalid, ChannelPrivate):
        logger.debug("Message already gone or not deletable")
    except Exception:
        logger.exception("Unexpected deletion failure")


async def schedule_delete(message: Any, delay: int = 0) -> None:
    if message is None:
        return
    if delay <= 0:
        await safe_delete(message)
        return
    heapq.heappush(_delete_heap, (time.monotonic() + delay, next(_delete_counter), message))
    _get_event().set()


async def _deletion_worker() -> None:
    event = _get_event()
    while True:
        try:
            if not _delete_heap:
                event.clear()
                await event.wait()
                continue
            due, _, message = _delete_heap[0]
            wait = due - time.monotonic()
            if wait > 0:
                try:
                    await asyncio.wait_for(event.wait(), timeout=wait)
                    event.clear()
                    continue
                except TimeoutError:
                    pass
            heapq.heappop(_delete_heap)
            await safe_delete(message)
        except asyncio.CancelledError:
            raise
        except Exception:
            logger.exception("Deletion worker error")
            await asyncio.sleep(1)


def start_deletion_worker() -> None:
    global _worker_task
    if _worker_task is None or _worker_task.done():
        _worker_task = asyncio.create_task(_deletion_worker())


async def stop_deletion_worker() -> None:
    global _worker_task, _delete_event
    if _worker_task is not None:
        _worker_task.cancel()
        try:
            await _worker_task
        except (asyncio.CancelledError, Exception):
            pass
        _worker_task = None
    _delete_event = None
    _delete_heap.clear()
