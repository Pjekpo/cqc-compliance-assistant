"""API tests against a real MongoDB Atlas Local container loaded with the fake provider.

Needs MONGODB_URI pointing at a database where `LLM_PROVIDER=fake python -m ingest.load` has run
(CI does this). Skipped otherwise.
"""

import os

import pytest
from bson import ObjectId
from pymongo import MongoClient

os.environ.setdefault("LLM_PROVIDER", "fake")
os.environ.setdefault("RATE_LIMIT_PER_MINUTE", "1000")
DB_NAME = os.getenv("MONGODB_DB", "cqc_assistant")


def _db_ready() -> bool:
    uri = os.getenv("MONGODB_URI")
    if not uri:
        return False
    try:
        with MongoClient(uri, serverSelectionTimeoutMS=3000) as client:
            return client[DB_NAME].chunks.estimated_document_count() > 0
    except Exception:  # noqa: BLE001
        return False


pytestmark = pytest.mark.skipif(not _db_ready(), reason="needs MONGODB_URI with a loaded corpus")


@pytest.fixture(scope="module")
def client():
    from fastapi.testclient import TestClient

    from app.main import app

    return TestClient(app)


def test_health(client):
    body = client.get("/api/health").json()
    assert body["status"] == "ok" and body["chunks"] > 0


def test_ask_answers_with_citations_and_logs(client):
    r = client.post(
        "/api/ask", json={"question": "How long does a provider have to send CQC a written report under Regulation 17?"}
    )
    body = r.json()
    assert r.status_code == 200
    assert body["status"] == "answered"
    assert body["citations"] and all(c["url"].startswith("https://www.cqc.org.uk/") for c in body["citations"])
    assert "not legal advice" in body["disclaimer"]
    m = body["metrics"]
    for key in [
        "latency_ms",
        "prompt_tokens",
        "completion_tokens",
        "embedding_tokens",
        "cost_usd",
        "top_similarity",
        "retrieval_hits",
        "eval_score",
    ]:
        assert key in m
    assert body["request_id"]


def test_ask_refuses_out_of_scope(client):
    body = client.post("/api/ask", json={"question": "What is a good recipe for lasagne?"}).json()
    assert body["status"] == "refused" and body["refusal_reason"] == "weak_retrieval"
    assert body["citations"] == []


def test_ask_refuses_legal_advice_without_model_call(client):
    body = client.post("/api/ask", json={"question": "Should I sue my care home?"}).json()
    assert body["refusal_reason"] == "legal_advice"
    assert body["metrics"]["prompt_tokens"] == 0 and body["metrics"]["embedding_tokens"] == 0


def test_logged_question_is_redacted(client):
    body = client.post("/api/ask", json={"question": "My email is a.person@example.com. What is Regulation 17?"}).json()
    with MongoClient(os.environ["MONGODB_URI"]) as client:
        stored = client[DB_NAME].request_logs.find_one({"_id": ObjectId(body["request_id"])})["question_redacted"]
    assert "a.person@example.com" not in stored and "[EMAIL]" in stored


def test_rejects_long_questions(client):
    assert client.post("/api/ask", json={"question": "x" * 5000}).status_code == 422


def test_metrics_shape(client):
    body = client.get("/api/metrics?days=7").json()
    assert body["summary"]["requests"] >= 1
    for key in ["daily", "refusal_reasons", "eval_runs", "recent"]:
        assert key in body
    assert all("question_redacted" not in row for row in body["recent"])  # no question text on the public dashboard


def test_rate_limit_uses_client_ip_not_spoofed_header():
    from app import main

    main._hits.clear()
    original = main.settings.rate_limit_per_minute
    main.settings.rate_limit_per_minute = 2
    try:
        from fastapi.testclient import TestClient

        c = TestClient(main.app)
        q = {"question": "Should I sue my care home?"}  # guardrail path, no model cost
        codes = [c.post("/api/ask", json=q, headers={"X-Forwarded-For": f"10.0.0.{i}"}).status_code for i in range(3)]
        assert codes == [200, 200, 429]
    finally:
        main.settings.rate_limit_per_minute = original
        main._hits.clear()
