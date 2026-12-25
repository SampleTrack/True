import logging
from typing import Any

from pymongo.errors import OperationFailure

logger = logging.getLogger(__name__)


async def safe_index(
    collection: Any, keys: list[tuple[str, Any]], **kwargs: Any
) -> None:
    """Create a MongoDB index without crashing if a conflicting index already exists."""
    try:
        await collection.create_index(keys, **kwargs)
    except OperationFailure as error:
        logger.warning(
            "Could not create index %s on %s: %s",
            kwargs.get("name", keys),
            getattr(collection, "name", "collection"),
            error,
        )
