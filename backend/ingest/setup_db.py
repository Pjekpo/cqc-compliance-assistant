"""Create the collections, regular indexes and Atlas Search / Vector Search indexes.

Run (from backend/):  python -m ingest.setup_db
ingest.load calls this too, so you rarely need to run it on its own. Safe to re-run.

Atlas free clusters allow 3 search indexes; this project uses 2.
"""

from __future__ import annotations

import time

from pymongo import ASCENDING, DESCENDING
from pymongo.database import Database
from pymongo.operations import SearchIndexModel

from app.db import EMBEDDING_DIM, TEXT_INDEX, VECTOR_INDEX, get_db

SEARCH_INDEXES = {
    VECTOR_INDEX: (
        "vectorSearch",
        {"fields": [{"type": "vector", "path": "embedding", "numDimensions": EMBEDDING_DIM, "similarity": "cosine"}]},
    ),
    TEXT_INDEX: (
        "search",
        {
            "analyzer": "lucene.english",
            "mappings": {
                "dynamic": False,
                "fields": {"heading": {"type": "string"}, "content": {"type": "string"}},
            },
        },
    ),
}


def ensure_indexes(db: Database | None = None, wait: bool = True, timeout: int = 300) -> None:
    db = db if db is not None else get_db()
    existing_collections = set(db.list_collection_names())
    for name in ("documents", "chunks", "request_logs", "eval_runs"):
        if name not in existing_collections:
            db.create_collection(name)

    db.chunks.create_index([("url", ASCENDING), ("chunk_index", ASCENDING)], unique=True)
    db.request_logs.create_index([("created_at", DESCENDING)])
    db.request_logs.create_index([("source", ASCENDING), ("created_at", DESCENDING)])
    db.eval_runs.create_index([("created_at", DESCENDING)])

    current = {ix["name"]: ix for ix in db.chunks.list_search_indexes()}
    for name, (kind, definition) in SEARCH_INDEXES.items():
        if name not in current:
            db.chunks.create_search_index(SearchIndexModel(definition=definition, name=name, type=kind))
            print(f"Created {kind} index {name}")
        elif not _contains(current[name].get("latestDefinition", {}), definition):
            db.chunks.update_search_index(name, definition)
            print(f"Updated {kind} index {name}")

    if wait:
        wait_until_queryable(db, timeout)


def _contains(actual, expected) -> bool:
    """True if `actual` has every key/value of `expected` (Atlas adds defaults to stored definitions)."""
    if isinstance(expected, dict):
        return isinstance(actual, dict) and all(k in actual and _contains(actual[k], v) for k, v in expected.items())
    if isinstance(expected, list):
        return (
            isinstance(actual, list)
            and len(actual) == len(expected)
            and all(_contains(a, e) for a, e in zip(actual, expected))
        )
    return actual == expected


def wait_until_queryable(db: Database, timeout: int = 300) -> None:
    deadline = time.time() + timeout
    while time.time() < deadline:
        indexes = {ix["name"]: ix for ix in db.chunks.list_search_indexes()}
        if all(indexes.get(n, {}).get("queryable") for n in SEARCH_INDEXES):
            return
        time.sleep(3)
    raise TimeoutError(f"Search indexes not queryable after {timeout}s: {list(SEARCH_INDEXES)}")


def wait_until_synced(db: Database, timeout: int = 180) -> int:
    """Search indexes update asynchronously after writes. Wait until every chunk is searchable."""
    expected = db.chunks.count_documents({})
    deadline = time.time() + timeout
    indexed = -1
    while time.time() < deadline:
        meta = list(
            db.chunks.aggregate(
                [{"$searchMeta": {"index": TEXT_INDEX, "exists": {"path": "content"}, "count": {"type": "total"}}}]
            )
        )
        indexed = meta[0]["count"]["total"] if meta else 0
        if indexed == expected:
            time.sleep(2)  # the vector index is fed by the same change stream; give it a moment
            return indexed
        time.sleep(2)
    raise TimeoutError(f"Search index has {indexed} of {expected} chunks after {timeout}s")


if __name__ == "__main__":
    ensure_indexes()
    print("Collections and indexes ready.")
