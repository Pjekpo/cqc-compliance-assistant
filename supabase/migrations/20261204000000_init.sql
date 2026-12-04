-- CQC Compliance Assistant schema: corpus, hybrid retrieval, request monitoring, eval runs.
-- Works on Supabase and on plain Postgres 16 with pgvector (used in CI).

create schema if not exists extensions;
create extension if not exists vector with schema extensions;

-- Corpus ---------------------------------------------------------------------

create table if not exists public.documents (
  id            bigint generated always as identity primary key,
  url           text not null unique,
  title         text not null,
  last_updated  text,                -- "Page last updated" date shown on the CQC page
  retrieved     date not null,       -- when we fetched it
  content_hash  text not null,
  created_at    timestamptz not null default now()
);

create table if not exists public.chunks (
  id            bigint generated always as identity primary key,
  document_id   bigint not null references public.documents(id) on delete cascade,
  chunk_index   int not null,
  heading       text not null,       -- "Page title > Section > Subsection"
  content       text not null,
  token_count   int not null,
  content_hash  text not null,
  embedding     extensions.vector(1536) not null,
  fts           tsvector generated always as (
                  setweight(to_tsvector('english', heading), 'A') ||
                  setweight(to_tsvector('english', content), 'B')
                ) stored,
  unique (document_id, chunk_index)
);

create index if not exists chunks_embedding_hnsw
  on public.chunks using hnsw (embedding extensions.vector_cosine_ops);
create index if not exists chunks_fts_gin on public.chunks using gin (fts);

-- Hybrid search: cosine similarity (pgvector) + full-text rank, fused with
-- reciprocal rank fusion. Full text catches exact terms like "Regulation 17"
-- that embeddings can blur. The embedding is passed as text so callers do not
-- need the vector type on their search_path.
create or replace function public.hybrid_search(
  query_text      text,
  query_embedding text,
  match_count     int default 6,
  candidate_count int default 40,
  rrf_k           int default 50
)
returns table (
  chunk_id      bigint,
  url           text,
  title         text,
  last_updated  text,
  heading       text,
  content       text,
  similarity    double precision,
  rrf_score     double precision
)
language sql stable
set search_path = public, extensions
as $$
  with q as (
    select query_embedding::vector(1536) as emb,
           to_tsquery('english', nullif(replace(plainto_tsquery('english', query_text)::text, '&', '|'), '')) as tsq
  ),
  semantic as (
    select c.id, row_number() over (order by c.embedding <=> q.emb) as rnk
    from chunks c, q
    order by c.embedding <=> q.emb
    limit candidate_count
  ),
  keyword as (
    select c.id, row_number() over (order by ts_rank_cd(c.fts, q.tsq) desc) as rnk
    from chunks c, q
    where q.tsq is not null and c.fts @@ q.tsq
    order by ts_rank_cd(c.fts, q.tsq) desc
    limit candidate_count
  ),
  fused as (
    select coalesce(s.id, k.id) as id,
           coalesce(1.0 / (rrf_k + s.rnk), 0.0) + coalesce(1.0 / (rrf_k + k.rnk), 0.0) as score
    from semantic s
    full outer join keyword k on s.id = k.id
  )
  select c.id, d.url, d.title, d.last_updated, c.heading, c.content,
         1 - (c.embedding <=> q.emb) as similarity,
         f.score as rrf_score
  from fused f
  join chunks c on c.id = f.id
  join documents d on d.id = c.document_id
  cross join q
  order by f.score desc
  limit match_count;
$$;

-- Monitoring -------------------------------------------------------------------

create table if not exists public.eval_runs (
  id                bigint generated always as identity primary key,
  created_at        timestamptz not null default now(),
  git_sha           text,
  git_ref           text,
  provider          text not null,
  chat_model        text not null,
  embedding_model   text not null,
  n_questions       int not null,
  correctness       real not null,
  citation_accuracy real not null,
  refusal_accuracy  real not null,
  false_refusal_rate real not null,
  avg_latency_ms    int,
  total_cost_usd    numeric(12, 6),
  passed            boolean not null,
  report            jsonb not null default '{}'::jsonb
);

create table if not exists public.request_logs (
  id                bigint generated always as identity primary key,
  created_at        timestamptz not null default now(),
  source            text not null default 'web',      -- web | eval | api
  eval_run_id       bigint references public.eval_runs(id) on delete set null,
  question_redacted text,                              -- PII-redacted before storage
  status            text not null,                     -- answered | refused | error
  refusal_reason    text,
  provider          text,
  chat_model        text,
  latency_ms        int,
  retrieval_ms      int,
  generation_ms     int,
  prompt_tokens     int default 0,
  completion_tokens int default 0,
  embedding_tokens  int default 0,
  cost_usd          numeric(12, 6) default 0,
  top_similarity    real,
  retrieval_hits    int,
  citations         int,
  citation_valid    boolean,
  eval_score        real,                              -- 0..1
  eval_method       text                               -- citation_coverage | llm_judge | key_facts
);

create index if not exists request_logs_created_at on public.request_logs (created_at desc);
create index if not exists request_logs_source on public.request_logs (source, created_at desc);

-- Security: the API talks to Postgres directly with a server-side connection
-- string. Row level security with no policies blocks the public anon key from
-- reading logs or writing to the corpus through Supabase's REST API.
alter table public.documents    enable row level security;
alter table public.chunks       enable row level security;
alter table public.request_logs enable row level security;
alter table public.eval_runs    enable row level security;
