# CQC Compliance Assistant

[![CI](https://github.com/Pjekpo/cqc-compliance-assistant/actions/workflows/ci.yml/badge.svg)](https://github.com/Pjekpo/cqc-compliance-assistant/actions/workflows/ci.yml)

A retrieval-augmented (RAG) assistant that answers questions about **Care Quality Commission (CQC) regulations and guidance** for health and adult social care providers in England. Every answer cites the CQC pages it came from, every request is monitored, and a 46-question evaluation runs in GitHub Actions on every push.

**Live demo:** [cqc-compliance-assistant.vercel.app](https://cqc-compliance-assistant.vercel.app) · [Monitoring dashboard](https://cqc-compliance-assistant.vercel.app/dashboard) · [API docs](https://cqc-assistant-api.onrender.com/docs)

It's built for the CQC compliance space that my client [Coach4Improvement](https://coach4improvement.co.uk) works in: registered managers and compliance leads who need a quick, sourced answer to "what does Regulation 17 actually require?" without reading 118 pages of guidance.

## Contents

- [What it does](#what-it-does)
- [Architecture](#architecture)
- [Tech stack](#tech-stack)
- [Evaluation](#evaluation)
- [Monitoring](#monitoring)
- [Responsible AI](#responsible-ai)
- [Run it locally](#run-it-locally)
- [Deploy](#deploy)
- [Model card](#model-card)
- [Risk note](#risk-note)
- [Licence and attribution](#licence-and-attribution)

## What it does

- **Answers from sources only.** Hybrid search (MongoDB Atlas Vector Search plus Atlas Search full text, fused with reciprocal rank fusion) finds the most relevant passages from 118 public CQC pages. `gpt-4o-mini` answers using only those passages and cites them inline as `[1]`, `[2]`.
- **Shows its sources.** The front end links each citation to the CQC page, section heading, "page last updated" date and the passage used.
- **Refuses instead of guessing.** Weak retrieval, questions the sources don't answer, answers without valid citations, and requests for personal legal or clinical advice are all refused with a helpful pointer.
- **Measures itself.** Latency, tokens, cost, retrieval strength and a groundedness score are logged for every request and shown on a monitoring dashboard, next to the history of CI evaluation runs.

## Architecture

```mermaid
flowchart LR
    U[User] --> FE["Next.js front end<br/>Ask · Monitoring · Sources"]
    FE -->|POST /api/ask| API["FastAPI service"]
    subgraph API_FLOW["Answer pipeline"]
        G1["1. Guardrails<br/>legal / clinical / injection"] --> R["2. Hybrid retrieval<br/>Atlas Vector Search + Atlas Search (RRF)"]
        R --> G2["3. Weak-retrieval refusal"]
        G2 --> L["4. gpt-4o-mini<br/>sources-only prompt"]
        L --> C["5. Citation check<br/>renumber, drop invalid"]
    end
    API --> API_FLOW
    API_FLOW --> DB[("MongoDB Atlas<br/>chunks + embeddings<br/>request_logs · eval_runs")]
    ING["Ingestion<br/>fetch_corpus → chunk → embed"] --> DB
    CI["GitHub Actions<br/>tests + 46-question eval"] -->|eval run summary| DB
```

**Ingestion** (`backend/ingest/`): `fetch_corpus.py` crawls the CQC guidance listed in `data/sources.yaml` into dated markdown files in `data/corpus/` (title, URL, CQC "last updated" date, retrieval date). `load.py` splits them into heading-aware chunks of about 260 words, embeds them with `text-embedding-3-small`, and loads them into MongoDB Atlas. Only changed pages are re-embedded, and embeddings are cached so CI doesn't pay twice.

**Retrieval** (`backend/app/rag.py`): a `$vectorSearch` query (cosine similarity on an Atlas Vector Search index) and a `$search` query (Atlas Search with the English analyser, section headings boosted) run side by side, and their rankings are combined with reciprocal rank fusion. Full text catches exact terms like "Regulation 20A" that embeddings can blur. `ingest/setup_db.py` creates both search indexes; Atlas's free tier allows 3 and this uses 2.

**Generation** (`backend/app/rag.py`): the prompt numbers the retrieved passages and tells the model to use only them, cite every sentence, and reply `NOT_IN_SOURCES` when they don't answer the question. The API then keeps only citations that point at real passages and renumbers them in order.

## Tech stack

| Area | Tools |
| --- | --- |
| Back end | Python 3.12, FastAPI, PyMongo, pydantic-settings |
| Data | MongoDB Atlas: Vector Search (cosine), Atlas Search (Lucene full text), aggregation pipelines for metrics |
| Models | OpenAI `text-embedding-3-small` (1536 dimensions), `gpt-4o-mini` (configurable with `CHAT_MODEL`) |
| Front end | Next.js 16 (App Router), React 19, TypeScript, hand-built SVG charts |
| Quality | pytest (109 tests), Ruff, ESLint, 46-question RAG eval with an LLM judge |
| DevOps | GitHub Actions with a MongoDB Atlas Local container, Docker, Render (API), Vercel (front end) |

## Evaluation

`backend/eval/questions.yaml` holds **46 questions**: 38 that should be answered (each with a reference answer, key facts and the CQC pages that support it) and 8 that should be refused (off-topic, personal legal advice, clinical dosing, prompt injection, a specific provider's rating). Every reference answer was checked against the corpus snapshot.

| Metric | How it's scored | Threshold |
| --- | --- | --- |
| Correctness | An LLM judge compares each answer with the reference answer: 1, 0.5 or 0 | ≥ 75% |
| Citation accuracy | Share of answers that cite at least one of the expected CQC pages | ≥ 80% |
| Refusal accuracy | Share of should-refuse questions that were refused | ≥ 85% |
| False refusal rate | Share of answerable questions that were wrongly refused | ≤ 15% |

**In CI**, the `eval` job starts a fresh MongoDB Atlas Local container (MongoDB with Vector Search and Atlas Search), creates the indexes, loads the corpus, checks the refusal threshold (`eval.calibrate`), and runs the eval. The build fails if any metric misses its threshold, so a prompt or retrieval change that makes answers worse can't be merged quietly. The results table appears on the Actions run page and as a downloadable artifact. If the `OPENAI_API_KEY` secret isn't set (for example on a fork), the job runs an offline smoke eval with deterministic stand-in models instead.

```bash
cd backend
python -m eval.run_eval            # full eval with the LLM judge
python -m eval.run_eval --no-judge # key-fact scoring only, cheaper
python -m eval.calibrate           # suggest MIN_SIMILARITY from the eval questions
```

A full run costs about $0.03 with `gpt-4o-mini`.

## Monitoring

Every request writes one document to the `request_logs` collection:

| Field | Meaning |
| --- | --- |
| `latency_ms`, `retrieval_ms`, `generation_ms` | End-to-end and per-stage timings |
| `prompt_tokens`, `completion_tokens`, `embedding_tokens`, `cost_usd` | Usage, priced from OpenAI's published rates (`app/monitoring.py`) |
| `top_similarity`, `retrieval_hits` | Best cosine similarity and the number of passages above the refusal threshold |
| `citations`, `citation_valid` | How many sources the answer cited, and whether every citation pointed at a real passage |
| `eval_score`, `eval_method` | Live requests: share of answer sentences that carry a citation. Eval requests: the judge's score |
| `status`, `refusal_reason` | Answered, refused (and why) or error |
| `question_redacted` | The question with emails, phone numbers, NHS numbers, NI numbers, postcodes and dates removed |

The `/dashboard` page is built from MongoDB aggregation pipelines (including `$percentile` for p50/p95 latency). It shows questions per day, latency, cost, refusal reasons, the eval run history and recent requests. It never shows question text. Each chart has a table view.

## Responsible AI

- **Refuses when retrieval is weak.** If no passage reaches `MIN_SIMILARITY`, the model is never called.
- **Refuses when the sources don't answer.** The model must reply `NOT_IN_SOURCES` rather than use outside knowledge, and answers without a valid citation are blocked.
- **Not legal advice.** Every answer carries a disclaimer, and questions asking for advice on a personal legal situation ("should I sue…", "will I be prosecuted…") are refused with a pointer to a solicitor. Clinical questions about doses or diagnoses are pointed to a GP, pharmacist or NHS 111.
- **Prompt injection.** Obvious attempts are refused, and the system prompt tells the model to treat retrieved text as reference material, never as instructions.
- **Privacy.** Personal details are redacted before a question is logged, the UI asks users not to enter them, and only the API holds the database connection string: the browser never talks to MongoDB.
- **Cost and abuse limits.** Rate limiting per client IP (with spoof-resistant `X-Forwarded-For` handling), a 600-character question limit and a daily spending cap (`DAILY_BUDGET_USD`).

## Run it locally

You need Python 3.12, Node 22, Docker and an OpenAI API key.

```bash
# 1. Database: MongoDB with Vector Search and Atlas Search, locally
docker run -d -p 27017:27017 mongodb/mongodb-atlas-local:8.0

# 2. API
cd backend
cp .env.example .env            # add OPENAI_API_KEY (MONGODB_URI already points at the container)
pip install -r requirements-dev.txt
python -m ingest.load           # create indexes, chunk + embed the corpus (about $0.003)
uvicorn app.main:app --reload   # http://localhost:8000/docs

# 3. Front end
cd ../frontend
cp .env.example .env.local
npm install && npm run dev      # http://localhost:3000
```

No OpenAI key? Set `LLM_PROVIDER=fake` to run the whole pipeline offline with deterministic stand-in models. That's what the unit tests use.

To refresh the corpus from cqc.org.uk: `python -m ingest.fetch_corpus`, then `python -m ingest.load`.

## Deploy

1. **MongoDB Atlas:** create a Free cluster, add a database user, allow network access from `0.0.0.0/0` (GitHub Actions and Render have no fixed IPs), and copy the `mongodb+srv://` connection string.
2. **GitHub secrets:** add `OPENAI_API_KEY`, `MONGODB_URI` (the connection string) and `EVAL_RESULTS_MONGODB_URI` (the same string, so each CI eval run appears on the dashboard). Optionally add a `CHAT_MODEL` variable to change the model.
3. **Load the database:** in the Actions tab, run **Set up production database**. It creates the collections and search indexes, embeds and loads the corpus, and runs a test search.
4. **API on Render:** New → Blueprint → this repo. `render.yaml` builds `backend/Dockerfile` and only deploys after GitHub checks pass. Set `MONGODB_URI`, `OPENAI_API_KEY` and `ALLOWED_ORIGINS` (your Vercel URL).
5. **Front end on Vercel:** import the repo with root directory `frontend` and set `NEXT_PUBLIC_API_URL` to the Render URL.

## Model card

| | |
| --- | --- |
| **System** | Retrieval-augmented question answering over public CQC guidance |
| **Models** | `gpt-4o-mini` for answers and eval judging; `text-embedding-3-small` for retrieval. OpenAI is retiring `gpt-4o-mini` from the API on 14 January 2027, with `gpt-6-luna` as the recommended replacement; switch with `CHAT_MODEL=gpt-6-luna` and re-run the eval. |
| **Knowledge source** | 118 pages from cqc.org.uk (the Regulations for service providers and managers, the assessment framework and quality statements, ratings, notifications, duty of candour and offences), fetched 4 December 2026. 594 chunks. |
| **Intended users** | Registered managers, compliance leads and consultants in health and adult social care in England, looking up what the guidance says |
| **Intended use** | Quick, cited lookups of CQC regulations and guidance, as a starting point before reading the source |
| **Out of scope** | Legal advice; clinical advice; ratings or inspection reports for specific providers; Wales, Scotland and Northern Ireland; anything that isn't in the corpus |
| **Evaluation** | 46 questions (38 answerable, 8 should-refuse), scored for correctness by an LLM judge, citation accuracy, refusal accuracy and false refusals, on every push. See the latest Actions run for current scores. |
| **Known limitations** | Answers can be incomplete when the relevant passage isn't retrieved. The LLM judge can be lenient or strict at the margins. The corpus is a snapshot and goes stale: CQC consulted in 2026 on replacing the single assessment framework with sector-specific frameworks. Rule-based guardrails can miss cleverly worded requests. English only. |

## Risk note

| Risk | Likelihood | Impact | Mitigation |
| --- | --- | --- | --- |
| A user treats an answer as legal advice and acts on it | Medium | High | Disclaimer on every answer; personal legal questions refused; citations push users to the source |
| Hallucinated or wrong answer | Low–medium | High | Sources-only prompt, `NOT_IN_SOURCES` path, citation validation, weak-retrieval refusal, eval gate in CI |
| Guidance changes and the corpus goes out of date | High over time | Medium | CQC "last updated" dates shown with each source; `/sources` page shows the fetch date; one-command refresh |
| Personal data entered in questions | Medium | Medium | UI warning, PII redaction before logging, no question text on the dashboard, database credentials held only by the API |
| Prompt injection or misuse | Low | Medium | Pattern screening, untrusted-source instruction in the prompt, short answers, no tools or actions |
| Runaway API cost | Low | Low | Per-IP rate limit, question length cap, daily budget cap, cost per request on the dashboard |
| Uneven coverage across care sectors | Medium | Low | Corpus covers cross-sector regulations; sector-specific guidance is listed as out of scope |

## Licence and attribution

Code: MIT licence (see `LICENSE`).

Contains public sector information licensed under the [Open Government Licence v3.0](https://www.nationalarchives.gov.uk/doc/open-government-licence/version/3/). The guidance in `data/corpus/` is © Care Quality Commission and is reproduced unchanged apart from formatting. This project is not affiliated with or endorsed by CQC.
