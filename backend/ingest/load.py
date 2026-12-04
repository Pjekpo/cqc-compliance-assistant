"""Chunk the corpus, embed it and load it into Postgres/Supabase.

Run (from backend/):  python -m ingest.load
Only documents whose content changed are re-embedded. Embeddings are also cached
on disk (.cache/embeddings-<model>.jsonl) so CI runs do not pay to embed twice.
"""

from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path

from app.config import get_settings
from app.db import get_conn, to_vector_literal
from app.providers import get_provider

from .chunk import CHUNKER_VERSION, chunk_doc, parse_doc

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
    CACHE_DIR.mkdir(exist_ok=True)
    cache_path = CACHE_DIR / f"embeddings-{provider.embedding_model}.jsonl"
    cache = load_cache(cache_path)
    new_cache_rows: list[str] = []

    docs = [parse_doc(p.read_text()) for p in sorted(CORPUS.glob("*.md"))]
    total_chunks = embedded = embed_tokens = changed = 0

    with get_conn() as conn:
        if args.rebuild:
            conn.execute("delete from documents")
        existing = dict(conn.execute("select url, content_hash from documents").fetchall())
        urls = {d.url for d in docs}
        stale = [u for u in existing if u not in urls]
        if stale:
            conn.execute("delete from documents where url = any(%s)", (stale,))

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
            with conn.transaction():
                conn.execute("delete from documents where url = %s", (doc.url,))
                doc_id = conn.execute(
                    "insert into documents (url, title, last_updated, retrieved, content_hash) "
                    "values (%s, %s, %s, %s, %s) returning id",
                    (doc.url, doc.title, doc.last_updated, doc.retrieved, version),
                ).fetchone()[0]
                with conn.cursor() as cur:
                    cur.executemany(
                        "insert into chunks (document_id, chunk_index, heading, content, token_count, content_hash, embedding) "
                        "values (%s, %s, %s, %s, %s, %s, %s)",
                        [
                            (
                                doc_id,
                                c.index,
                                c.heading,
                                c.content,
                                c.token_count,
                                c.content_hash,
                                to_vector_literal(cache[c.content_hash]),
                            )
                            for c in chunks
                        ],
                    )

    if new_cache_rows and provider.name != "fake":  # fake vectors are free to recompute
        with cache_path.open("a") as f:
            f.write("\n".join(new_cache_rows) + "\n")
    print(
        f"{len(docs)} documents, {total_chunks} chunks. Updated {changed} documents, removed {len(stale)}. "
        f"Embedded {embedded} new chunks ({embed_tokens} tokens) with {provider.embedding_model}."
    )


if __name__ == "__main__":
    main()
