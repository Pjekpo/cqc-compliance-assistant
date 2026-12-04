"use client";

import { getSources, type Source } from "@/lib/api";
import { useEffect, useState } from "react";

export default function SourcesPage() {
  const [sources, setSources] = useState<Source[] | null>(null);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    getSources()
      .then(setSources)
      .catch((e: Error) => setError(e.message));
  }, []);

  const retrieved = sources?.[0]?.retrieved;
  return (
    <>
      <h1>Sources</h1>
      <p className="lede">
        The assistant only answers from these public CQC pages{retrieved ? `, last fetched on ${retrieved}` : ""}. CQC
        is consulting on new sector-specific assessment frameworks, so check cqc.org.uk for anything newer.
      </p>
      {error && <p className="error">{error}</p>}
      {!sources && !error && <p className="empty">Loading…</p>}
      {sources && (
        <div className="card table-scroll">
          <table>
            <caption className="hint" style={{ textAlign: "left", paddingBottom: 8 }}>
              {sources.length} pages · {sources.reduce((n, s) => n + s.chunks, 0)} indexed chunks
            </caption>
            <thead>
              <tr>
                <th>Page</th>
                <th>CQC last updated</th>
                <th>Chunks</th>
              </tr>
            </thead>
            <tbody>
              {sources.map((s) => (
                <tr key={s.url}>
                  <td>
                    <a href={s.url} target="_blank" rel="noreferrer">
                      {s.title}
                    </a>
                  </td>
                  <td>{s.last_updated || "Not stated"}</td>
                  <td>{s.chunks}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
    </>
  );
}
