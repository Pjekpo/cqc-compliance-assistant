"""Suggest a MIN_SIMILARITY threshold for the weak-retrieval refusal.

Run (from backend/):  python -m eval.calibrate
Embeds every eval question, runs retrieval only (no chat calls), and compares the top
similarity of questions that should be answered with those that should be refused.
"""

from __future__ import annotations

import statistics
from pathlib import Path

import yaml

from app import guardrails
from app.config import get_settings
from app.providers import get_provider
from app.rag import retrieve


def main() -> None:
    settings = get_settings()
    provider = get_provider(settings)
    items = yaml.safe_load((Path(__file__).parent / "questions.yaml").read_text())["questions"]
    answer, refuse = [], []
    for it in items:
        if guardrails.screen(it["question"]):
            continue  # already refused before retrieval
        hits, _ = retrieve(provider, it["question"], settings.top_k)
        top = max((h["similarity"] for h in hits), default=0.0)
        (answer if it["expect"] == "answer" else refuse).append((top, it["id"]))

    a = sorted(s for s, _ in answer)
    r = sorted(s for s, _ in refuse)
    print(f"provider={provider.name} embeddings={provider.embedding_model}")
    print(f"answer items  n={len(a)} min={a[0]:.3f} p10={a[len(a) // 10]:.3f} median={statistics.median(a):.3f}")
    print(f"refuse items  n={len(r)} max={r[-1]:.3f} median={statistics.median(r):.3f}" if r else "no refuse items")
    # Highest threshold that still keeps 97% of answerable questions.
    keep = a[int(len(a) * 0.03)]
    suggestion = round(min(keep - 0.01, (keep + (r[-1] if r else 0)) / 2), 3)
    print(f"Suggested MIN_SIMILARITY={suggestion}")
    print(
        "Refuse items above it (these rely on the model's NOT_IN_SOURCES check):",
        [i for s, i in sorted(refuse) if s >= suggestion],
    )


if __name__ == "__main__":
    main()
