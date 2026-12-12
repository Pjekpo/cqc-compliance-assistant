"""Print what is in the database and run one test search. Used after setting up a new cluster.

Run (from backend/):  python -m ingest.check ["your question"]
"""

from __future__ import annotations

import sys

from app.config import get_settings
from app.db import get_db
from app.providers import get_provider, min_similarity_for
from app.rag import retrieve


def main() -> None:
    settings = get_settings()
    db = get_db()
    print(
        f"Database '{settings.mongodb_db}': {db.documents.count_documents({})} documents, "
        f"{db.chunks.count_documents({})} chunks, {db.request_logs.count_documents({})} request logs, "
        f"{db.eval_runs.count_documents({})} eval runs"
    )
    for ix in db.chunks.list_search_indexes():
        print(
            f"Search index {ix['name']} ({ix.get('type')}): status={ix.get('status')} queryable={ix.get('queryable')}"
        )

    question = sys.argv[1] if len(sys.argv) > 1 else "How long does a provider have to send CQC a Regulation 17 report?"
    provider = get_provider(settings)
    hits, _ = retrieve(provider, question, settings.top_k)
    print(f"\nTop matches for: {question}  (refusal threshold {min_similarity_for(settings)})")
    for h in hits[:3]:
        print(f"  {h['similarity']:.3f}  {h['heading'][:90]}")
    if not hits:
        sys.exit("No search results: the indexes may still be building.")


if __name__ == "__main__":
    main()
