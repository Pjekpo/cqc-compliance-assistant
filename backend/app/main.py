"""FastAPI service: /api/ask, /api/metrics, /api/sources, /api/health."""

from __future__ import annotations

import logging
import time
from collections import defaultdict, deque

from fastapi import FastAPI, HTTPException, Query, Request
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel, Field

from . import monitoring, rag
from .config import get_settings
from .db import get_conn
from .providers import get_provider

logging.basicConfig(level=logging.INFO)
settings = get_settings()
app = FastAPI(title="CQC Compliance Assistant", version="1.0.0")
app.add_middleware(
    CORSMiddleware, allow_origins=settings.origins, allow_methods=["GET", "POST"], allow_headers=["Content-Type"]
)

_provider = None


def provider():
    global _provider
    if _provider is None:
        _provider = get_provider(settings)
    return _provider


# Rate limiting ------------------------------------------------------------------
_hits: dict[str, deque] = defaultdict(deque)


def client_ip(request: Request) -> str:
    """Only trust X-Forwarded-For entries added by our own proxies (TRUSTED_PROXY_HOPS)."""
    if settings.trusted_proxy_hops > 0:
        chain = [p.strip() for p in request.headers.get("x-forwarded-for", "").split(",") if p.strip()]
        if len(chain) >= settings.trusted_proxy_hops:
            return chain[-settings.trusted_proxy_hops]
    return request.client.host if request.client else "unknown"


def check_rate_limit(ip: str) -> None:
    now = time.time()
    window = _hits[ip]
    while window and now - window[0] > 60:
        window.popleft()
    if len(window) >= settings.rate_limit_per_minute:
        raise HTTPException(429, "Too many questions. Please wait a minute and try again.")
    window.append(now)


# Routes ---------------------------------------------------------------------------
class AskRequest(BaseModel):
    question: str = Field(min_length=3)


@app.post("/api/ask")
def ask(body: AskRequest, request: Request):
    question = body.question.strip()
    if len(question) > settings.max_question_chars:
        raise HTTPException(422, f"Please keep questions under {settings.max_question_chars} characters.")
    check_rate_limit(client_ip(request))
    if settings.log_requests and settings.daily_budget_usd > 0:
        if monitoring.spend_today_usd() >= settings.daily_budget_usd:
            raise HTTPException(503, "The assistant has reached today's usage budget. Please try again tomorrow.")
    try:
        return rag.answer_question(question, source="web", settings=settings, provider=provider()).to_dict()
    except Exception as e:  # log the failure for the dashboard, return a clean error
        logging.exception("ask failed")
        if settings.log_requests:
            monitoring.log_request(
                {
                    "source": "web",
                    "status": "error",
                    "refusal_reason": type(e).__name__,
                    "provider": settings.llm_provider,
                    "chat_model": settings.chat_model,
                }
            )
        raise HTTPException(500, "Something went wrong answering that question.") from e


@app.get("/api/metrics")
def get_metrics(days: int = Query(14, ge=1, le=90), source: str = Query("web", pattern="^(web|eval)$")):
    return monitoring.metrics(days, source)


@app.get("/api/sources")
def sources():
    with get_conn() as conn:
        rows = conn.execute(
            "select d.title, d.url, d.last_updated, d.retrieved::text, count(c.id) "
            "from documents d left join chunks c on c.document_id = d.id group by d.id order by d.title"
        ).fetchall()
    return [dict(zip(["title", "url", "last_updated", "retrieved", "chunks"], r)) for r in rows]


@app.get("/api/health")
def health():
    with get_conn() as conn:
        chunks = conn.execute("select count(*) from chunks").fetchone()[0]
    return {"status": "ok", "chunks": chunks, "provider": settings.llm_provider, "chat_model": settings.chat_model}
