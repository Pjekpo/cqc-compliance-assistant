"use client";

import { BarList, ColumnChart, LineChart } from "@/components/Charts";
import { getMetrics, REFUSAL_LABELS, type Metrics } from "@/lib/api";
import { useEffect, useState } from "react";

const RANGES = [7, 14, 30, 90];
const pct = (v: number) => `${Math.round(v * 100)}%`;
const usd = (v: number) => (v >= 1 ? `$${v.toFixed(2)}` : v >= 0.01 ? `$${v.toFixed(3)}` : `$${v.toFixed(4)}`);
const ms = (v: number) => (v >= 1000 ? `${(v / 1000).toFixed(1)} s` : `${Math.round(v)} ms`);
const num = (v: number) => (v >= 10000 ? `${(v / 1000).toFixed(1)}K` : Math.round(v).toLocaleString("en-GB"));

function Tile({ label, value, note }: { label: string; value: string; note?: string }) {
  return (
    <div className="tile">
      <div className="tile-label">{label}</div>
      <div className="tile-value">{value}</div>
      {note && <div className="tile-note">{note}</div>}
    </div>
  );
}

export default function DashboardPage() {
  const [days, setDays] = useState(14);
  const [data, setData] = useState<Metrics | null>(null);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    let live = true;
    getMetrics(days)
      .then((d) => live && (setData(d), setError(null)))
      .catch((e: Error) => live && setError(e.message));
    return () => {
      live = false;
    };
  }, [days]);

  const s = data?.summary;
  const runs = data ? [...data.eval_runs].reverse() : [];
  const latestRun = data?.eval_runs[0];
  const maxCost = Math.max(0, ...(data?.daily.map((d) => d.cost_usd) ?? []));
  const costDigits = maxCost >= 0.5 ? 2 : maxCost >= 0.05 ? 3 : 4;

  return (
    <>
      <h1>Monitoring</h1>
      <p className="lede">
        Every question is logged with its latency, token use, cost, retrieval strength and a groundedness score (the
        share of answer sentences that cite a source). Questions are stored with personal details redacted and are not
        shown here. Evaluation runs come from the CI pipeline on every push.
      </p>
      <div className="toolbar" role="group" aria-label="Time range">
        <span className="hint">Time range</span>
        <div className="seg">
          {RANGES.map((r) => (
            <button key={r} type="button" aria-pressed={days === r} onClick={() => setDays(r)}>
              {r} days
            </button>
          ))}
        </div>
      </div>
      {error && <p className="error">Couldn&apos;t load metrics: {error}</p>}
      {!data && !error && <p className="empty">Loading…</p>}
      {data && s && (
        <>
          <div className="tiles">
            <Tile label="Questions" value={num(s.requests)} note={`${s.refused} refused · ${s.errors} errors`} />
            <Tile label="Answered" value={s.requests ? pct(s.answered / s.requests) : "–"} />
            <Tile
              label="Median latency"
              value={s.p50_latency_ms !== null ? ms(s.p50_latency_ms) : "–"}
              note={s.p95_latency_ms !== null ? `p95 ${ms(s.p95_latency_ms)}` : undefined}
            />
            <Tile label="Cost" value={usd(s.total_cost_usd)} note={s.avg_tokens ? `${num(s.avg_tokens)} tokens per question` : undefined} />
            <Tile
              label="Groundedness"
              value={s.avg_eval_score !== null ? pct(s.avg_eval_score) : "–"}
              note={s.avg_retrieval_hits !== null ? `${s.avg_retrieval_hits.toFixed(1)} strong matches per question` : undefined}
            />
            <Tile
              label="Latest eval"
              value={latestRun ? pct(latestRun.correctness) : "–"}
              note={latestRun ? `${latestRun.passed ? "Passed" : "Failed"} · ${latestRun.chat_model}` : "No runs yet"}
            />
          </div>

          <div className="grid-2">
            <section className="card chart-card">
              <h3>Questions per day</h3>
              <p className="sub">Live questions from the web app</p>
              <ColumnChart data={data.daily.map((d) => ({ label: d.day, value: d.requests }))} format={num} valueName="Questions" />
            </section>
            <section className="card chart-card">
              <h3>Average latency per day</h3>
              <p className="sub">Retrieval plus generation, end to end</p>
              <LineChart
                labels={data.daily.map((d) => d.day)}
                series={[{ name: "Average latency", color: "var(--series-1)", values: data.daily.map((d) => d.avg_latency_ms) }]}
                format={ms}
              />
            </section>
            <section className="card chart-card">
              <h3>Cost per day</h3>
              <p className="sub">OpenAI usage in US dollars, at published prices</p>
              <ColumnChart
                data={data.daily.map((d) => ({ label: d.day, value: d.cost_usd }))}
                format={usd}
                tickFormat={(v) => `$${v.toFixed(costDigits)}`}
                valueName="Cost"
              />
            </section>
            <section className="card chart-card">
              <h3>Why questions were refused</h3>
              <p className="sub">Guardrails and weak-retrieval refusals</p>
              <BarList
                valueName="Refusals by reason"
                data={Object.entries(data.refusal_reasons).map(([k, v]) => ({ label: REFUSAL_LABELS[k] ?? k, value: v }))}
              />
            </section>
          </div>

          <section className="card chart-card" style={{ marginTop: 16 }}>
            <h3>Evaluation runs</h3>
            <p className="sub">Correctness and citation accuracy on the {latestRun?.n_questions ?? ""}-question test set, per CI run</p>
            <LineChart
              labels={runs.map((r) => r.created_at)}
              labelFormat={(l) => new Date(l).toLocaleDateString("en-GB", { day: "numeric", month: "short" })}
              series={[
                { name: "Correctness", color: "var(--series-1)", values: runs.map((r) => r.correctness) },
                { name: "Citation accuracy", color: "var(--series-2)", values: runs.map((r) => r.citation_accuracy) },
              ]}
              format={pct}
              max={1}
              width={880}
            />
            {data.eval_runs.length > 0 && (
              <div className="table-scroll" style={{ marginTop: 12 }}>
                <table>
                  <thead>
                    <tr>
                      <th>Run</th>
                      <th>Commit</th>
                      <th>Model</th>
                      <th>Correct</th>
                      <th>Citations</th>
                      <th>Refusals</th>
                      <th>False refusals</th>
                      <th>Result</th>
                    </tr>
                  </thead>
                  <tbody>
                    {data.eval_runs.slice(0, 8).map((r) => (
                      <tr key={r.id}>
                        <td>{new Date(r.created_at).toLocaleString("en-GB", { dateStyle: "short", timeStyle: "short" })}</td>
                        <td>{r.git_sha ?? "–"}</td>
                        <td>{r.chat_model}</td>
                        <td>{pct(r.correctness)}</td>
                        <td>{pct(r.citation_accuracy)}</td>
                        <td>{pct(r.refusal_accuracy)}</td>
                        <td>{pct(r.false_refusal_rate)}</td>
                        <td>
                          <span className={`status-pill ${r.passed ? "" : "failed"}`}>{r.passed ? "Passed" : "Failed"}</span>
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            )}
          </section>

          <h2>Recent questions</h2>
          <div className="card table-scroll">
            {data.recent.length === 0 ? (
              <p className="empty">No questions yet.</p>
            ) : (
              <table>
                <thead>
                  <tr>
                    <th>Time</th>
                    <th>Outcome</th>
                    <th>Latency</th>
                    <th>Tokens</th>
                    <th>Cost</th>
                    <th>Top similarity</th>
                    <th>Strong matches</th>
                    <th>Groundedness</th>
                  </tr>
                </thead>
                <tbody>
                  {data.recent.map((r, i) => (
                    <tr key={i}>
                      <td>{new Date(r.created_at).toLocaleString("en-GB", { dateStyle: "short", timeStyle: "short" })}</td>
                      <td>
                        <span className={`status-pill ${r.status}`}>
                          {r.status === "refused" ? REFUSAL_LABELS[r.refusal_reason ?? ""] ?? "Refused" : r.status}
                        </span>
                      </td>
                      <td>{r.latency_ms !== null ? ms(r.latency_ms) : "–"}</td>
                      <td>{r.tokens !== null ? num(r.tokens) : "–"}</td>
                      <td>{r.cost_usd !== null ? usd(r.cost_usd) : "–"}</td>
                      <td>{r.top_similarity !== null ? r.top_similarity.toFixed(2) : "–"}</td>
                      <td>{r.retrieval_hits ?? "–"}</td>
                      <td>{r.eval_score !== null ? pct(r.eval_score) : "–"}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            )}
          </div>
        </>
      )}
    </>
  );
}
