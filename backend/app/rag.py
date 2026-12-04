"""Retrieve, guard, generate, cite, log."""

from __future__ import annotations

import re
import time
from dataclasses import asdict, dataclass, field

from . import guardrails, monitoring
from .config import Settings, get_settings
from .db import get_conn, to_vector_literal
from .prompts import SYSTEM_PROMPT, build_user_prompt
from .providers import Provider, get_provider, min_similarity_for

CITATION_RE = re.compile(r"\[(\d{1,2})\]")
NOT_IN_SOURCES = "NOT_IN_SOURCES"


@dataclass
class Citation:
    n: int
    url: str
    title: str
    heading: str
    last_updated: str
    snippet: str


@dataclass
class AnswerResult:
    status: str  # answered | refused
    answer: str
    citations: list[Citation] = field(default_factory=list)
    refusal_reason: str | None = None
    disclaimer: str = guardrails.DISCLAIMER
    metrics: dict = field(default_factory=dict)
    request_id: int | None = None

    def to_dict(self) -> dict:
        return asdict(self)


def retrieve(provider: Provider, question: str, k: int) -> tuple[list[dict], int]:
    emb = provider.embed([question])
    with get_conn() as conn:
        rows = conn.execute(
            "select chunk_id, url, title, last_updated, heading, content, similarity, rrf_score "
            "from hybrid_search(%s, %s, %s)",
            (question, to_vector_literal(emb.vectors[0]), k),
        ).fetchall()
    keys = ["chunk_id", "url", "title", "last_updated", "heading", "content", "similarity", "rrf_score"]
    return [dict(zip(keys, r)) for r in rows], emb.tokens


def split_sentences(text: str) -> list[str]:
    parts = re.split(r"(?<=[.!?\]])\s+(?=[A-Z(\"'])|\n+", text)
    return [p.strip(" -*") for p in parts if len(re.sub(r"\[\d+\]", "", p).strip(" -*#:")) > 15]


def citation_coverage(answer: str) -> float:
    """Share of answer sentences that carry at least one citation: a cheap per-request groundedness score."""
    sentences = split_sentences(answer)
    if not sentences:
        return 0.0
    return round(sum(1 for s in sentences if CITATION_RE.search(s)) / len(sentences), 3)


def renumber_citations(answer: str, sources: list[dict]) -> tuple[str, list[Citation], bool]:
    """Keep only citations that point at real sources, renumber them 1..n in order of first use."""
    order: list[int] = []
    all_valid = True
    for m in CITATION_RE.finditer(answer):
        n = int(m.group(1))
        if 1 <= n <= len(sources):
            if n not in order:
                order.append(n)
        else:
            all_valid = False
    mapping = {old: new for new, old in enumerate(order, start=1)}

    def sub(m: re.Match) -> str:
        n = int(m.group(1))
        return f"[{mapping[n]}]" if n in mapping else ""

    cleaned = CITATION_RE.sub(sub, answer)
    cleaned = re.sub(r"(\[\d+\])(?:\1)+", r"\1", cleaned)
    citations = []
    for old in order:
        s = sources[old - 1]
        snippet = re.sub(r"\*\*|^…", "", s["content"])
        snippet = re.sub(r"(^|\n)\s*(?:[-*]|\d+\.)\s+", r"\1", snippet)
        snippet = re.sub(r"\s+", " ", snippet).strip()
        citations.append(
            Citation(
                mapping[old],
                s["url"],
                s["title"],
                s["heading"],
                s.get("last_updated") or "",
                snippet[:280] + ("…" if len(snippet) > 280 else ""),
            )
        )
    return cleaned.strip(), citations, all_valid


def answer_question(
    question: str,
    source: str = "web",
    settings: Settings | None = None,
    provider: Provider | None = None,
    eval_run_id: int | None = None,
) -> AnswerResult:
    settings = settings or get_settings()
    provider = provider or get_provider(settings)
    t0 = time.perf_counter()
    m = {
        "provider": provider.name,
        "chat_model": provider.chat_model,
        "retrieval_ms": 0,
        "generation_ms": 0,
        "prompt_tokens": 0,
        "completion_tokens": 0,
        "embedding_tokens": 0,
        "top_similarity": None,
        "retrieval_hits": 0,
        "citations": 0,
        "citation_valid": None,
        "eval_score": None,
        "eval_method": None,
    }

    def finish(result: AnswerResult) -> AnswerResult:
        m["latency_ms"] = int((time.perf_counter() - t0) * 1000)
        m["cost_usd"] = monitoring.cost_usd(
            provider.chat_model,
            m["prompt_tokens"],
            m["completion_tokens"],
            provider.embedding_model,
            m["embedding_tokens"],
        )
        result.metrics = dict(m)
        if settings.log_requests:
            result.request_id = monitoring.log_request(
                {
                    **m,
                    "source": source,
                    "eval_run_id": eval_run_id,
                    "status": result.status,
                    "refusal_reason": result.refusal_reason,
                    "question_redacted": guardrails.redact_pii(question)[:1000],
                }
            )
        return result

    def refuse(reason: str) -> AnswerResult:
        return finish(AnswerResult("refused", guardrails.REFUSAL_MESSAGES[reason], refusal_reason=reason))

    # 1. Screen the request before spending anything on it.
    blocked = guardrails.screen(question)
    if blocked:
        return refuse(blocked.reason)

    # 2. Retrieve.
    t = time.perf_counter()
    hits, m["embedding_tokens"] = retrieve(provider, question, settings.top_k)
    m["retrieval_ms"] = int((time.perf_counter() - t) * 1000)
    threshold = min_similarity_for(settings)
    m["top_similarity"] = round(max((h["similarity"] for h in hits), default=0.0), 4)
    strong = [h for h in hits if h["similarity"] >= threshold]
    m["retrieval_hits"] = len(strong)

    # 3. Refuse when retrieval is weak rather than letting the model improvise.
    if len(strong) < settings.min_hits:
        return refuse("weak_retrieval")

    # 4. Generate from the retrieved sources only.
    t = time.perf_counter()
    chat = provider.chat(SYSTEM_PROMPT, build_user_prompt(question, hits), settings.max_answer_tokens)
    m["generation_ms"] = int((time.perf_counter() - t) * 1000)
    m["prompt_tokens"], m["completion_tokens"] = chat.prompt_tokens, chat.completion_tokens
    m["chat_model"] = chat.model

    if NOT_IN_SOURCES in chat.text:
        return refuse("not_in_sources")

    # 5. Check citations: every answer must point at the sources it used.
    text, citations, all_valid = renumber_citations(chat.text, hits)
    m["citations"], m["citation_valid"] = len(citations), all_valid and bool(citations)
    if not citations:
        return refuse("no_citations")
    m["eval_score"], m["eval_method"] = citation_coverage(text), "citation_coverage"
    return finish(AnswerResult("answered", text, citations))
