"""The one MongoDB client."""

from pymongo import AsyncMongoClient

from src_leadagent.config import settings

_client: AsyncMongoClient | None = None


def get_db():
    global _client
    if _client is None:
        _client = AsyncMongoClient(settings.mongodb_uri, serverSelectionTimeoutMS=2000, tz_aware=True)
    return _client[settings.mongodb_db]
