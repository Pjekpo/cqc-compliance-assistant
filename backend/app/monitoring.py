"""Cost calculation, request logging and dashboard metrics."""

from __future__ import annotations

import datetime as dt
import logging
import time

from .db import get_db

log = logging.getLogger(__name__)

# USD per 1M tokens (input, output), Standard tier.
# Source: https://developers.openai.com/api/docs/pricing (checked 4 Dec 2026).
PRICING: dict[str, tuple[float, float]] = {
    "gpt-4o-mini": (0.15, 0.60),
    "gpt-6-luna": (0.10, 0.50),
    "text-embedding-3-small": (0.02, 0.0),
}


def _price(model: str) -> tuple[float, float]:
    for name, price in PRICING.items():
        if model == name or model.startswith(name + "-"):  # dated snapshots, e.g. gpt-4o-mini-2024-07-18
            return price
    return (0.0, 0.0)


def cost_usd(
    chat_model: str, prompt_tokens: int, completion_tokens: int, embedding_model: str, embedding_tokens: int
) -> float:
    cin, cout = _price(chat_model)
    ein, _ = _price(embedding_model)
    return round((prompt_tokens * cin + completion_tokens * cout + embedding_tokens * ein) / 1_000_000, 6)


LOG_FIELDS = (
    "source",
    "eval_run_id",
    "question_redacted",
    "status",
    "refusal_reason",
    "provider",
    "chat_model",
    "latency_ms",
    "retrieval_ms",
    "generation_ms",
    "prompt_tokens",
    "completion_tokens",
    "embedding_tokens",
    "cost_usd",
    "top_similarity",
    "retrieval_hits",
    "citations",
    "citation_valid",
    "eval_score",
    "eval_method",
)


def now() -> dt.datetime:
    return dt.datetime.now(dt.UTC)


def log_request(record: dict) -> str | None:
    """Insert one request_logs document. Never raises: monitoring must not break answering."""
    try:
        doc = {k: record[k] for k in LOG_FIELDS if k in record}
        doc["created_at"] = now()
        return str(get_db().request_logs.insert_one(doc).inserted_id)
    except Exception:  # noqa: BLE001
        log.exception("request log failed")
        return None


_spend_cache: dict[str, float] = {"at": 0.0, "value": 0.0}


def spend_today_usd() -> float:
    """Today's live spend (eval runs excluded), cached for 30 seconds."""
    if time.time() - _spend_cache["at"] < 30:
        return _spend_cache["value"]
    start = now().replace(hour=0, minute=0, second=0, microsecond=0)
    rows = list(
        get_db().request_logs.aggregate(
            [
                {"$match": {"source": {"$ne": "eval"}, "created_at": {"$gte": start}}},
                {"$group": {"_id": None, "total": {"$sum": "$cost_usd"}}},
            ]
        )
    )
    value = float(rows[0]["total"]) if rows else 0.0
    _spend_cache.update(at=time.time(), value=value)
    return value


def _iso(value) -> str:
    return value.astimezone(dt.UTC).strftime("%Y-%m-%dT%H:%M:%SZ") if value else ""


def _r(value, digits: int = 4):
    return round(value, digits) if isinstance(value, float) else value


TOKENS = {
    "$add": [
        {"$ifNull": ["$prompt_tokens", 0]},
        {"$ifNull": ["$completion_tokens", 0]},
        {"$ifNull": ["$embedding_tokens", 0]},
    ]
}
ANSWERED_SCORE = {"$cond": [{"$eq": ["$status", "answered"]}, "$eval_score", None]}


def metrics(days: int = 14, source: str = "web") -> dict:
    days = max(1, min(days, 90))
    db = get_db()
    match = {"$match": {"source": source, "created_at": {"$gte": now() - dt.timedelta(days=days)}}}

    summary_rows = list(
        db.request_logs.aggregate(
            [
                match,
                {
                    "$group": {
                        "_id": None,
                        "requests": {"$sum": 1},
                        "answered": {"$sum": {"$cond": [{"$eq": ["$status", "answered"]}, 1, 0]}},
                        "refused": {"$sum": {"$cond": [{"$eq": ["$status", "refused"]}, 1, 0]}},
                        "errors": {"$sum": {"$cond": [{"$eq": ["$status", "error"]}, 1, 0]}},
                        "latency": {"$percentile": {"input": "$latency_ms", "p": [0.5, 0.95], "method": "approximate"}},
                        "avg_tokens": {"$avg": TOKENS},
                        "total_cost_usd": {"$sum": "$cost_usd"},
                        "avg_top_similarity": {"$avg": "$top_similarity"},
                        "avg_retrieval_hits": {"$avg": "$retrieval_hits"},
                        "avg_eval_score": {"$avg": ANSWERED_SCORE},
                    }
                },
            ]
        )
    )
    s = summary_rows[0] if summary_rows else {}
    latency = s.get("latency") or [None, None]
    summary = {
        "requests": s.get("requests", 0),
        "answered": s.get("answered", 0),
        "refused": s.get("refused", 0),
        "errors": s.get("errors", 0),
        "p50_latency_ms": latency[0],
        "p95_latency_ms": latency[1],
        "avg_tokens": _r(s.get("avg_tokens"), 1),
        "total_cost_usd": round(s.get("total_cost_usd", 0.0), 6),
        "avg_top_similarity": _r(s.get("avg_top_similarity")),
        "avg_retrieval_hits": _r(s.get("avg_retrieval_hits"), 2),
        "avg_eval_score": _r(s.get("avg_eval_score")),
    }

    daily = [
        {
            "day": r["_id"],
            "requests": r["requests"],
            "avg_latency_ms": round(r["avg_latency_ms"]) if r["avg_latency_ms"] is not None else None,
            "cost_usd": round(r["cost_usd"], 6),
            "avg_eval_score": _r(r["avg_eval_score"]),
            "refused": r["refused"],
        }
        for r in db.request_logs.aggregate(
            [
                match,
                {
                    "$group": {
                        "_id": {"$dateToString": {"format": "%Y-%m-%d", "date": "$created_at"}},
                        "requests": {"$sum": 1},
                        "avg_latency_ms": {"$avg": "$latency_ms"},
                        "cost_usd": {"$sum": "$cost_usd"},
                        "avg_eval_score": {"$avg": ANSWERED_SCORE},
                        "refused": {"$sum": {"$cond": [{"$eq": ["$status", "refused"]}, 1, 0]}},
                    }
                },
                {"$sort": {"_id": 1}},
            ]
        )
    ]

    refusals = {
        (r["_id"] or "unknown"): r["count"]
        for r in db.request_logs.aggregate(
            [
                match,
                {"$match": {"status": "refused"}},
                {"$group": {"_id": "$refusal_reason", "count": {"$sum": 1}}},
                {"$sort": {"count": -1}},
            ]
        )
    }

    eval_runs = [
        {
            "id": str(r["_id"]),
            "created_at": _iso(r["created_at"]),
            "git_sha": (r.get("git_sha") or "")[:7] or None,
            "chat_model": r["chat_model"],
            "provider": r["provider"],
            "n_questions": r["n_questions"],
            "correctness": r["correctness"],
            "citation_accuracy": r["citation_accuracy"],
            "refusal_accuracy": r["refusal_accuracy"],
            "false_refusal_rate": r["false_refusal_rate"],
            "passed": r["passed"],
        }
        for r in db.eval_runs.find({}, {"report": 0}).sort("created_at", -1).limit(20)
    ]

    recent = [
        {
            "created_at": _iso(r["created_at"]),
            "status": r.get("status"),
            "refusal_reason": r.get("refusal_reason"),
            "latency_ms": r.get("latency_ms"),
            "tokens": (r.get("prompt_tokens") or 0)
            + (r.get("completion_tokens") or 0)
            + (r.get("embedding_tokens") or 0),
            "cost_usd": r.get("cost_usd"),
            "top_similarity": r.get("top_similarity"),
            "retrieval_hits": r.get("retrieval_hits"),
            "citations": r.get("citations"),
            "eval_score": r.get("eval_score"),
        }
        for r in db.request_logs.find({"source": source}, {"question_redacted": 0}).sort("created_at", -1).limit(25)
    ]
    return {
        "days": days,
        "source": source,
        "summary": summary,
        "daily": daily,
        "refusal_reasons": refusals,
        "eval_runs": eval_runs,
        "recent": recent,
    }
