"""Idempotent MongoDB index creation helpers."""

from __future__ import annotations

import logging
from typing import Any

from pymongo.errors import OperationFailure

logger = logging.getLogger(__name__)


async def safe_index(
    collection: Any,
    keys: list[tuple[str, Any]],
    *,
    name: str,
    **kwargs: Any,
) -> None:
    """Create an index without crashing on benign option/name conflicts."""
    try:
        await collection.create_index(keys, name=name, **kwargs)
    except OperationFailure as error:
        if error.code in (85, 86):  # IndexOptionsConflict / IndexKeySpecsConflict
            logger.warning(
                "Index %s conflict (%s); keeping existing index", name, error.details
            )
            return
        raise
