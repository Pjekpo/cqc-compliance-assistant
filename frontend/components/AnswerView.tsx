import type { Answer } from "@/lib/api";
import { REFUSAL_LABELS } from "@/lib/api";
import type { ReactNode } from "react";

/** Render answer text safely (no HTML injection): paragraphs, "- " bullets and [n] citation links. */
function withCitations(text: string, maxN: number): ReactNode[] {
  const out: ReactNode[] = [];
  const re = /\[(\d{1,2})\]/g;
  let last = 0;
  let m: RegExpExecArray | null;
  while ((m = re.exec(text))) {
    const n = Number(m[1]);
    out.push(text.slice(last, m.index));
    out.push(
      n >= 1 && n <= maxN ? (
        <a key={`${m.index}-${n}`} className="cite" href={`#source-${n}`} aria-label={`Source ${n}`}>
          {n}
        </a>
      ) : (
        m[0]
      ),
    );
    last = m.index + m[0].length;
  }
  out.push(text.slice(last));
  return out.map((t) => (typeof t === "string" ? t.replace(/\*\*/g, "") : t));
}

function AnswerBody({ text, maxN }: { text: string; maxN: number }) {
  const blocks = text.split(/\n{2,}/);
  return (
    <div className="answer-body">
      {blocks.map((block, i) => {
        const lines = block.split("\n").filter((l) => l.trim());
        const isList = lines.length > 0 && lines.every((l) => /^\s*([-*•]|\d+[.)])\s+/.test(l));
        if (isList) {
          return (
            <ul key={i}>
              {lines.map((l, j) => (
                <li key={j}>{withCitations(l.replace(/^\s*([-*•]|\d+[.)])\s+/, ""), maxN)}</li>
              ))}
            </ul>
          );
        }
        return <p key={i}>{withCitations(lines.join(" "), maxN)}</p>;
      })}
    </div>
  );
}

export default function AnswerView({ result }: { result: Answer }) {
  const m = result.metrics;
  if (result.status === "refused") {
    return (
      <section className="answer card refusal" aria-live="polite">
        <div className="refusal-tag">{REFUSAL_LABELS[result.refusal_reason ?? ""] ?? "Not answered"}</div>
        <p style={{ margin: 0 }}>{result.answer}</p>
      </section>
    );
  }
  return (
    <section className="answer card" aria-live="polite">
      <AnswerBody text={result.answer} maxN={result.citations.length} />
      <p className="disclaimer" role="note">
        {result.disclaimer}
      </p>
      <h2 style={{ marginTop: 20 }}>Sources</h2>
      <ol className="sources-list">
        {result.citations.map((c) => (
          <li key={c.n} id={`source-${c.n}`} className="source">
            <div className="source-head">
              <span className="cite">{c.n}</span>
              <a href={c.url} target="_blank" rel="noreferrer">
                {c.title}
              </a>
            </div>
            <div className="source-heading">
              {c.heading.split(" > ").slice(1).join(" › ") || c.title}
              {c.last_updated ? ` · CQC page updated ${c.last_updated}` : ""}
            </div>
            <p className="source-snippet">{c.snippet}</p>
          </li>
        ))}
      </ol>
      <div className="meta" aria-label="Request details">
        <span>{(m.latency_ms / 1000).toFixed(1)} s</span>
        <span>{(m.prompt_tokens + m.completion_tokens + m.embedding_tokens).toLocaleString("en-GB")} tokens</span>
        <span>${m.cost_usd.toFixed(5)}</span>
        <span>{m.retrieval_hits} strong matches</span>
        {m.top_similarity !== null && <span>top similarity {m.top_similarity.toFixed(2)}</span>}
        {m.eval_score !== null && <span>citation coverage {Math.round(m.eval_score * 100)}%</span>}
      </div>
    </section>
  );
}
