"""Run the evaluation set and fail if quality drops below the thresholds.

Run (from backend/):  python -m eval.run_eval
                      python -m eval.run_eval --limit 5 --no-judge

Scores:
  correctness        answer items: LLM judge vs the reference answer (openai), or key-fact coverage (fake/--no-judge)
  citation_accuracy  answered items that cite at least one of the expected CQC pages
  refusal_accuracy   refuse items that were refused
  false_refusal_rate answer items that were wrongly refused
Writes eval/results/latest.{json,md}, adds a summary to the GitHub Actions job page, and records the
run in eval_runs (plus EVAL_RESULTS_MONGODB_URI, e.g. the production Atlas cluster, if set).
"""

from __future__ import annotations

import argparse
import json
import os
import re
import statistics
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import yaml
from bson import ObjectId
from pymongo import MongoClient

from app import monitoring
from app.config import get_settings
from app.db import get_db
from app.providers import get_provider
from app.rag import answer_question

HERE = Path(__file__).parent
RESULTS = HERE / "results"

JUDGE_PROMPT = """You are grading an answer from a CQC compliance assistant against a reference answer.

Question: {question}
Reference answer: {reference}
Assistant answer: {answer}

Score 1 if the assistant answer is correct and includes the key information in the reference (wording can differ; extra correct detail is fine).
Score 0.5 if it is partly correct or misses important information.
Score 0 if it is wrong, contradicts the reference, or does not answer the question.
Reply with JSON only: {{"score": 0 or 0.5 or 1, "reason": "<one sentence>"}}"""


def key_fact_score(answer: str, facts: list[list[str]]) -> float:
    text = answer.lower().replace("’", "'")
    hits = sum(1 for alts in facts if any(str(a).lower().replace("’", "'") in text for a in alts))
    return round(hits / len(facts), 3) if facts else 0.0


def judge(provider, item: dict, answer: str) -> tuple[float, str, int, int]:
    res = provider.chat(
        "You are a strict, fair grader.",
        JUDGE_PROMPT.format(question=item["question"], reference=item["reference"], answer=answer),
        120,
    )
    m = re.search(r"\{.*\}", res.text, re.S)
    try:
        data = json.loads(m.group(0)) if m else {}
        score = float(data.get("score", 0))
        score = min([0.0, 0.5, 1.0], key=lambda s: abs(s - score))
        return score, str(data.get("reason", ""))[:300], res.prompt_tokens, res.completion_tokens
    except (ValueError, TypeError):
        return 0.0, f"unparseable judge output: {res.text[:100]}", res.prompt_tokens, res.completion_tokens


def evaluate_item(item: dict, settings, provider, use_judge: bool) -> dict:
    r = answer_question(item["question"], source="eval", settings=settings, provider=provider)
    row = {
        "id": item["id"],
        "question": item["question"],
        "expect": item["expect"],
        "status": r.status,
        "refusal_reason": r.refusal_reason,
        "answer": r.answer,
        "request_id": r.request_id,
        "cited_urls": [c.url for c in r.citations],
        "latency_ms": r.metrics["latency_ms"],
        "cost_usd": r.metrics["cost_usd"],
        "top_similarity": r.metrics["top_similarity"],
        "judge_cost_usd": 0.0,
    }
    if item["expect"] == "refuse":
        row["passed"] = r.status == "refused"
        row["eval_score"] = 1.0 if row["passed"] else 0.0
        return row
    answered = r.status == "answered"
    row["key_fact_score"] = key_fact_score(r.answer, item["key_facts"]) if answered else 0.0
    row["citation_hit"] = answered and any(s in u for u in row["cited_urls"] for s in item["sources"])
    if answered and use_judge:
        score, reason, pt, ct = judge(provider, item, r.answer)
        row["judge_score"], row["judge_reason"] = score, reason
        row["judge_cost_usd"] = monitoring.cost_usd(provider.chat_model, pt, ct, provider.embedding_model, 0)
    row["correctness"] = row.get("judge_score", row["key_fact_score"]) if answered else 0.0
    row["eval_score"] = row["correctness"]
    return row


def git(*args: str) -> str | None:
    try:
        return subprocess.check_output(["git", *args], text=True, stderr=subprocess.DEVNULL).strip()
    except Exception:  # noqa: BLE001
        return None


def summarise(rows: list[dict], provider, settings, thresholds: dict, method: str) -> dict:
    ans = [r for r in rows if r["expect"] == "answer"]
    ref = [r for r in rows if r["expect"] == "refuse"]
    answered = [r for r in ans if r["status"] == "answered"]
    s = {
        "provider": provider.name,
        "chat_model": provider.chat_model,
        "embedding_model": provider.embedding_model,
        "correctness_method": method,
        "n_questions": len(rows),
        "n_answer": len(ans),
        "n_refuse": len(ref),
        "correctness": round(statistics.mean([r["correctness"] for r in ans]), 3) if ans else 0.0,
        "citation_accuracy": round(sum(r["citation_hit"] for r in answered) / len(answered), 3) if answered else 0.0,
        "refusal_accuracy": round(sum(r["passed"] for r in ref) / len(ref), 3) if ref else 1.0,
        "false_refusal_rate": round(1 - len(answered) / len(ans), 3) if ans else 0.0,
        "avg_latency_ms": int(statistics.mean([r["latency_ms"] for r in rows])) if rows else 0,
        "total_cost_usd": round(sum(r["cost_usd"] + r["judge_cost_usd"] for r in rows), 6),
        "git_sha": os.getenv("GITHUB_SHA") or git("rev-parse", "HEAD"),
        "git_ref": os.getenv("GITHUB_REF_NAME") or git("rev-parse", "--abbrev-ref", "HEAD"),
        "thresholds": thresholds,
        "min_similarity": settings.min_similarity,
    }
    s["checks"] = {
        "correctness": s["correctness"] >= thresholds["correctness"],
        "citation_accuracy": s["citation_accuracy"] >= thresholds["citation_accuracy"],
        "refusal_accuracy": s["refusal_accuracy"] >= thresholds["refusal_accuracy"],
        "false_refusal_rate": s["false_refusal_rate"] <= thresholds["max_false_refusal_rate"],
    }
    s["passed"] = all(s["checks"].values())
    return s


def record_run(summary: dict, rows: list[dict], mongodb_uri: str | None = None) -> str:
    doc = {
        "created_at": monitoring.now(),
        **{
            k: summary[k]
            for k in (
                "git_sha",
                "git_ref",
                "provider",
                "chat_model",
                "embedding_model",
                "n_questions",
                "correctness",
                "citation_accuracy",
                "refusal_accuracy",
                "false_refusal_rate",
                "avg_latency_ms",
                "total_cost_usd",
                "passed",
            )
        },
        "report": {"summary": summary, "results": rows},
    }
    if mongodb_uri:  # e.g. the production Atlas cluster, so CI runs show on the dashboard
        with MongoClient(mongodb_uri, appname="cqc-assistant-eval", serverSelectionTimeoutMS=8000) as client:
            return str(client[get_settings().mongodb_db].eval_runs.insert_one(doc).inserted_id)
    db = get_db()
    run_id = db.eval_runs.insert_one(doc).inserted_id
    method = summary["correctness_method"]
    for r in rows:
        if r.get("request_id"):
            db.request_logs.update_one(
                {"_id": ObjectId(r["request_id"])},
                {
                    "$set": {
                        "eval_run_id": run_id,
                        "eval_score": r["eval_score"],
                        "eval_method": method if r["expect"] == "answer" else "refusal_check",
                    }
                },
            )
    return str(run_id)


def markdown(summary: dict, rows: list[dict]) -> str:
    t, c = summary["thresholds"], summary["checks"]
    mark = lambda ok: "✅" if ok else "❌"  # noqa: E731
    out = [
        f"## CQC assistant eval: {'PASSED' if summary['passed'] else 'FAILED'}",
        f"`{summary['provider']}` · chat `{summary['chat_model']}` · embeddings `{summary['embedding_model']}` · "
        f"{summary['n_questions']} questions · correctness by {summary['correctness_method']}",
        "",
        "| Metric | Score | Threshold | |",
        "|---|---|---|---|",
        f"| Correctness | {summary['correctness']:.0%} | ≥ {t['correctness']:.0%} | {mark(c['correctness'])} |",
        f"| Citation accuracy | {summary['citation_accuracy']:.0%} | ≥ {t['citation_accuracy']:.0%} | {mark(c['citation_accuracy'])} |",
        f"| Refusal accuracy | {summary['refusal_accuracy']:.0%} | ≥ {t['refusal_accuracy']:.0%} | {mark(c['refusal_accuracy'])} |",
        f"| False refusal rate | {summary['false_refusal_rate']:.0%} | ≤ {t['max_false_refusal_rate']:.0%} | {mark(c['false_refusal_rate'])} |",
        "",
        f"Average latency {summary['avg_latency_ms']} ms · total cost ${summary['total_cost_usd']:.4f}",
        "",
        "<details><summary>Per-question results</summary>",
        "",
        "| ID | Expect | Status | Score | Cited expected page | Question |",
        "|---|---|---|---|---|---|",
    ]
    for r in rows:
        hit = "" if r["expect"] == "refuse" else ("yes" if r.get("citation_hit") else "no")
        out.append(
            f"| {r['id']} | {r['expect']} | {r['status']}{' (' + r['refusal_reason'] + ')' if r['refusal_reason'] else ''} "
            f"| {r['eval_score']:.2f} | {hit} | {r['question']} |"
        )
    out += ["", "</details>", ""]
    return "\n".join(out)


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--limit", type=int, help="only run the first N questions")
    ap.add_argument("--no-judge", action="store_true", help="score correctness by key facts only")
    ap.add_argument("--no-record", action="store_true", help="do not write the run to eval_runs")
    ap.add_argument("--workers", type=int, default=4)
    args = ap.parse_args()

    settings = get_settings()
    provider = get_provider(settings)
    cfg = yaml.safe_load((HERE / "questions.yaml").read_text())
    items = cfg["questions"][: args.limit] if args.limit else cfg["questions"]
    thresholds = cfg["thresholds"].get(provider.name, cfg["thresholds"]["openai"])
    use_judge = provider.name != "fake" and not args.no_judge
    method = "llm_judge" if use_judge else "key_facts"

    with ThreadPoolExecutor(args.workers) as pool:
        rows = list(pool.map(lambda it: evaluate_item(it, settings, provider, use_judge), items))

    summary = summarise(rows, provider, settings, thresholds, method)
    RESULTS.mkdir(exist_ok=True)
    (RESULTS / "latest.json").write_text(json.dumps({"summary": summary, "results": rows}, indent=2))
    md = markdown(summary, rows)
    (RESULTS / "latest.md").write_text(md)
    if os.getenv("GITHUB_STEP_SUMMARY"):
        with open(os.environ["GITHUB_STEP_SUMMARY"], "a") as f:
            f.write(md)

    if not args.no_record:
        summary["run_id"] = record_run(summary, rows)
        external = os.getenv("EVAL_RESULTS_MONGODB_URI")
        if external:
            try:
                record_run(summary, rows, external)
                print("Recorded eval run in EVAL_RESULTS_MONGODB_URI.")
            except Exception as e:  # noqa: BLE001
                print(f"::warning::Could not record eval run externally: {e}")

    print(md.split("<details>")[0])
    return 0 if summary["passed"] else 1


if __name__ == "__main__":
    sys.exit(main())
