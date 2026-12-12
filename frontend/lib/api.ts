export const API_URL = (process.env.NEXT_PUBLIC_API_URL ?? "http://localhost:8000").replace(/\/$/, "");

export type Citation = {
  n: number;
  url: string;
  title: string;
  heading: string;
  last_updated: string;
  snippet: string;
};

export type AnswerMetrics = {
  latency_ms: number;
  retrieval_ms: number;
  generation_ms: number;
  prompt_tokens: number;
  completion_tokens: number;
  embedding_tokens: number;
  cost_usd: number;
  top_similarity: number | null;
  retrieval_hits: number;
  citations: number;
  eval_score: number | null;
  chat_model: string;
};

export type Answer = {
  status: "answered" | "refused";
  answer: string;
  citations: Citation[];
  refusal_reason: string | null;
  disclaimer: string;
  metrics: AnswerMetrics;
  request_id: string | null;
};

export type DailyRow = {
  day: string;
  requests: number;
  avg_latency_ms: number | null;
  cost_usd: number;
  avg_eval_score: number | null;
  refused: number;
};

export type EvalRun = {
  id: number;
  created_at: string;
  git_sha: string | null;
  chat_model: string;
  provider: string;
  n_questions: number;
  correctness: number;
  citation_accuracy: number;
  refusal_accuracy: number;
  false_refusal_rate: number;
  passed: boolean;
};

export type RecentRow = {
  created_at: string;
  status: string;
  refusal_reason: string | null;
  latency_ms: number | null;
  tokens: number | null;
  cost_usd: number | null;
  top_similarity: number | null;
  retrieval_hits: number | null;
  citations: number | null;
  eval_score: number | null;
};

export type Metrics = {
  days: number;
  summary: {
    requests: number;
    answered: number;
    refused: number;
    errors: number;
    p50_latency_ms: number | null;
    p95_latency_ms: number | null;
    avg_tokens: number | null;
    total_cost_usd: number;
    avg_top_similarity: number | null;
    avg_retrieval_hits: number | null;
    avg_eval_score: number | null;
  };
  daily: DailyRow[];
  refusal_reasons: Record<string, number>;
  eval_runs: EvalRun[];
  recent: RecentRow[];
};

export type Source = { title: string; url: string; last_updated: string; retrieved: string; chunks: number };

async function request<T>(path: string, init?: RequestInit): Promise<T> {
  const res = await fetch(`${API_URL}${path}`, { ...init, cache: "no-store" });
  if (!res.ok) {
    let detail = `Request failed (${res.status})`;
    try {
      const body = await res.json();
      if (typeof body?.detail === "string") detail = body.detail;
    } catch {
      /* keep the generic message */
    }
    throw new Error(detail);
  }
  return res.json() as Promise<T>;
}

export const ask = (question: string) =>
  request<Answer>("/api/ask", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ question }),
  });

export const getMetrics = (days: number) => request<Metrics>(`/api/metrics?days=${days}`);
export const getSources = () => request<Source[]>("/api/sources");

export const REFUSAL_LABELS: Record<string, string> = {
  weak_retrieval: "Weak retrieval",
  not_in_sources: "Not in sources",
  no_citations: "No citations",
  legal_advice: "Legal advice request",
  clinical_advice: "Clinical advice request",
  prompt_injection: "Prompt injection",
};
