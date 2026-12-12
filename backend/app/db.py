"""MongoDB connection (Atlas in production, the Atlas Local container in CI and tests)."""

from __future__ import annotations

import atexit

from pymongo import MongoClient
from pymongo.database import Database

from .config import get_settings

# Atlas Search / Vector Search index names on the chunks collection
VECTOR_INDEX = "chunks_vector"
TEXT_INDEX = "chunks_text"
EMBEDDING_DIM = 1536

_client: MongoClient | None = None


def get_client() -> MongoClient:
    global _client
    if _client is None:
        _client = MongoClient(
            get_settings().mongodb_uri,
            appname="cqc-compliance-assistant",
            serverSelectionTimeoutMS=8000,
            tz_aware=True,
        )
        atexit.register(close_client)
    return _client


def get_db() -> Database:
    return get_client()[get_settings().mongodb_db]


def close_client() -> None:
    global _client
    if _client is not None:
        _client.close()
        _client = None
