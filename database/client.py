import logging

from motor.motor_asyncio import AsyncIOMotorClient

from info import DATABASE_NAME, DATABASE_URI

logger = logging.getLogger(__name__)

mongo_client = AsyncIOMotorClient(
    DATABASE_URI,
    serverSelectionTimeoutMS=5000,
    connectTimeoutMS=5000,
    maxPoolSize=50,
    retryWrites=True,
    tz_aware=True,
)

database = mongo_client[DATABASE_NAME]


async def ping_database() -> None:
    """Raise if MongoDB is unreachable. Call this during startup."""
    await database.command("ping")


async def close_database() -> None:
    mongo_client.close()
