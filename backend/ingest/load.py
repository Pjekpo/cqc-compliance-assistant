"""Chunk the corpus, embed it and load it into MongoDB Atlas.

Run (from backend/):  python -m ingest.load
Creates the collections and search indexes if needed. Only documents whose content changed are
re-embedded. Embeddings are also cached on disk (.cache/embeddings-<model>.jsonl) so CI runs do
not pay to embed twice.
"""

from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path

from app.config import get_settings
from app.db import get_db
from app.providers import get_provider

from .chunk import CHUNKER_VERSION, chunk_doc, parse_doc
from .setup_db import ensure_indexes, wait_until_synced

ROOT = Path(__file__).resolve().parents[2]
CORPUS = ROOT / "data" / "corpus"
CACHE_DIR = ROOT / ".cache"


def load_cache(path: Path) -> dict[str, list[float]]:
    cache: dict[str, list[float]] = {}
    if path.exists():
        for line in path.read_text().splitlines():
            row = json.loads(line)
            cache[row["h"]] = row["v"]
    return cache


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--rebuild", action="store_true", help="drop and reload every document")
    args = ap.parse_args()

    settings = get_settings()
    provider = get_provider(settings)
    db = get_db()
    ensure_indexes(db)

    CACHE_DIR.mkdir(exist_ok=True)
    cache_path = CACHE_DIR / f"embeddings-{provider.embedding_model}.jsonl"
    cache = load_cache(cache_path)
    new_cache_rows: list[str] = []

    docs = [parse_doc(p.read_text()) for p in sorted(CORPUS.glob("*.md"))]
    total_chunks = embedded = embed_tokens = changed = 0

    if args.rebuild:
        db.documents.delete_many({})
        db.chunks.delete_many({})
    existing = {d["_id"]: d.get("version") for d in db.documents.find({}, {"version": 1})}
    urls = {d.url for d in docs}
    stale = [u for u in existing if u not in urls]
    if stale:
        db.chunks.delete_many({"url": {"$in": stale}})
        db.documents.delete_many({"_id": {"$in": stale}})

    for doc in docs:
        chunks = chunk_doc(doc)
        total_chunks += len(chunks)
        # re-embed when the page, the chunker or the embedding model changes
        version = hashlib.sha256(
            f"{doc.content_hash}:{CHUNKER_VERSION}:{provider.embedding_model}".encode()
        ).hexdigest()[:16]
        if existing.get(doc.url) == version:
            continue
        changed += 1
        missing = [c for c in chunks if c.content_hash not in cache]
        if missing:
            result = provider.embed([c.embedding_text() for c in missing])
            embed_tokens += result.tokens
            embedded += len(missing)
            for c, vec in zip(missing, result.vectors):
                cache[c.content_hash] = vec
                new_cache_rows.append(json.dumps({"h": c.content_hash, "v": [round(x, 7) for x in vec]}))

        db.chunks.delete_many({"url": doc.url})
        db.chunks.insert_many(
            [
                {
                    "url": doc.url,
                    "title": doc.title,
                    "last_updated": doc.last_updated,
                    "chunk_index": c.index,
                    "heading": c.heading,
                    "content": c.content,
                    "token_count": c.token_count,
                    "content_hash": c.content_hash,
                    "embedding": cache[c.content_hash],
                }
                for c in chunks
            ]
        )
        db.documents.replace_one(
            {"_id": doc.url},
            {
                "title": doc.title,
                "last_updated": doc.last_updated,
                "retrieved": doc.retrieved,
                "version": version,
                "chunks": len(chunks),
            },
            upsert=True,
        )

    if new_cache_rows and provider.name != "fake":  # fake vectors are free to recompute
        with cache_path.open("a") as f:
            f.write("\n".join(new_cache_rows) + "\n")

    indexed = wait_until_synced(db)
    print(
        f"{len(docs)} documents, {total_chunks} chunks ({indexed} searchable). Updated {changed} documents, "
        f"removed {len(stale)}. Embedded {embedded} new chunks ({embed_tokens} tokens) with {provider.embedding_model}."
    )


if __name__ == "__main__":
    main()
