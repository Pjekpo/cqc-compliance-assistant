"""Cost calculation, request logging and dashboard metrics."""

from __future__ import annotations

import logging
import time
from decimal import Decimal

from .db import get_conn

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


LOG_COLUMNS = (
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


def log_request(record: dict) -> int | None:
    """Insert one request log row. Never raises: monitoring must not break answering."""
    try:
        cols = [c for c in LOG_COLUMNS if c in record]
        sql = f"insert into request_logs ({', '.join(cols)}) values ({', '.join(['%s'] * len(cols))}) returning id"
        with get_conn() as conn:
            return conn.execute(sql, [record[c] for c in cols]).fetchone()[0]
    except Exception:  # noqa: BLE001
        log.exception("request log failed")
        return None


_spend_cache: dict[str, float] = {"at": 0.0, "value": 0.0}


def spend_today_usd() -> float:
    """Today's live spend (eval runs excluded), cached for 30 seconds."""
    if time.time() - _spend_cache["at"] < 30:
        return _spend_cache["value"]
    with get_conn() as conn:
        value = conn.execute(
            "select coalesce(sum(cost_usd), 0) from request_logs "
            "where source <> 'eval' and created_at >= date_trunc('day', now())"
        ).fetchone()[0]
    _spend_cache.update(at=time.time(), value=float(value))
    return float(value)


def _num(v):
    if isinstance(v, Decimal):
        return float(v)
    return v


def metrics(days: int = 14, source: str = "web") -> dict:
    days = max(1, min(days, 90))
    with get_conn() as conn:
        cur = conn.cursor()
        summary_row = cur.execute(
            """
            select count(*),
                   count(*) filter (where status = 'answered'),
                   count(*) filter (where status = 'refused'),
                   count(*) filter (where status = 'error'),
                   percentile_cont(0.5) within group (order by latency_ms),
                   percentile_cont(0.95) within group (order by latency_ms),
                   avg(prompt_tokens + completion_tokens + embedding_tokens),
                   coalesce(sum(cost_usd), 0),
                   avg(top_similarity),
                   avg(retrieval_hits),
                   avg(eval_score) filter (where status = 'answered')
            from request_logs
            where source = %s and created_at >= now() - make_interval(days => %s)
            """,
            (source, days),
        ).fetchone()
        keys = [
            "requests",
            "answered",
            "refused",
            "errors",
            "p50_latency_ms",
            "p95_latency_ms",
            "avg_tokens",
            "total_cost_usd",
            "avg_top_similarity",
            "avg_retrieval_hits",
            "avg_eval_score",
        ]
        summary = {k: _num(v) for k, v in zip(keys, summary_row)}

        daily = [
            dict(zip(["day", "requests", "avg_latency_ms", "cost_usd", "avg_eval_score", "refused"], map(_num, r)))
            for r in cur.execute(
                """
                select to_char(date_trunc('day', created_at), 'YYYY-MM-DD'), count(*),
                       round(avg(latency_ms)), coalesce(sum(cost_usd), 0),
                       avg(eval_score) filter (where status = 'answered'),
                       count(*) filter (where status = 'refused')
                from request_logs
                where source = %s and created_at >= now() - make_interval(days => %s)
                group by 1 order by 1
                """,
                (source, days),
            ).fetchall()
        ]
        refusals = dict(
            cur.execute(
                """
                select coalesce(refusal_reason, 'unknown'), count(*) from request_logs
                where source = %s and status = 'refused' and created_at >= now() - make_interval(days => %s)
                group by 1 order by 2 desc
                """,
                (source, days),
            ).fetchall()
        )
        eval_runs = [
            dict(
                zip(
                    [
                        "id",
                        "created_at",
                        "git_sha",
                        "chat_model",
                        "provider",
                        "n_questions",
                        "correctness",
                        "citation_accuracy",
                        "refusal_accuracy",
                        "false_refusal_rate",
                        "passed",
                    ],
                    map(_num, r),
                )
            )
            for r in cur.execute(
                """
                select id, to_char(created_at, 'YYYY-MM-DD"T"HH24:MI:SS"Z"'), left(git_sha, 7), chat_model, provider,
                       n_questions, correctness, citation_accuracy, refusal_accuracy, false_refusal_rate, passed
                from eval_runs order by created_at desc limit 20
                """
            ).fetchall()
        ]
        recent = [
            dict(
                zip(
                    [
                        "created_at",
                        "status",
                        "refusal_reason",
                        "latency_ms",
                        "tokens",
                        "cost_usd",
                        "top_similarity",
                        "retrieval_hits",
                        "citations",
                        "eval_score",
                    ],
                    map(_num, r),
                )
            )
            for r in cur.execute(
                """
                select to_char(created_at, 'YYYY-MM-DD"T"HH24:MI:SS"Z"'), status, refusal_reason, latency_ms,
                       prompt_tokens + completion_tokens + embedding_tokens, cost_usd,
                       top_similarity, retrieval_hits, citations, eval_score
                from request_logs where source = %s order by created_at desc limit 25
                """,
                (source,),
            ).fetchall()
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
