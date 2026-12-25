"""Lazy Motor MongoDB client and lifecycle helpers."""

from __future__ import annotations

from motor.motor_asyncio import AsyncIOMotorClient, AsyncIOMotorDatabase

from app.config import get_settings

_client: AsyncIOMotorClient | None = None


def get_client() -> AsyncIOMotorClient:
    global _client
    if _client is None:
        settings = get_settings()
        _client = AsyncIOMotorClient(
            settings.database_uri,
            serverSelectionTimeoutMS=5000,
            connectTimeoutMS=5000,
            maxPoolSize=50,
            retryWrites=True,
            tz_aware=True,
        )
    return _client


def get_database() -> AsyncIOMotorDatabase:
    return get_client()[get_settings().database_name]


async def ping_database() -> None:
    """Raise if MongoDB is unreachable."""
    await get_database().command("ping")


async def close_database() -> None:
    global _client
    if _client is not None:
        _client.close()
        _client = None
