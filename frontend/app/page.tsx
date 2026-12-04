"use client";

import AnswerView from "@/components/AnswerView";
import { ask, type Answer } from "@/lib/api";
import { useState } from "react";

const EXAMPLES = [
  "What are the 3 criteria for a notifiable safety incident?",
  "How long do I have to send CQC a Regulation 17 report?",
  "Where must we display our CQC rating?",
  "When must a registered manager tell CQC about an absence?",
];
const MAX_CHARS = 600;

export default function AskPage() {
  const [question, setQuestion] = useState("");
  const [result, setResult] = useState<Answer | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [loading, setLoading] = useState(false);

  async function submit(q: string) {
    const text = q.trim();
    if (text.length < 3 || loading) return;
    setLoading(true);
    setError(null);
    setResult(null);
    try {
      setResult(await ask(text));
    } catch (e) {
      setError(e instanceof Error ? e.message : "Something went wrong.");
    } finally {
      setLoading(false);
    }
  }

  return (
    <>
      <h1>Ask about CQC regulations</h1>
      <p className="lede">
        Answers come only from public CQC guidance for health and adult social care providers in England, and every
        answer links to the pages it used. If the guidance doesn&apos;t cover your question, the assistant says so.
      </p>
      <form
        className="ask-form"
        onSubmit={(e) => {
          e.preventDefault();
          submit(question);
        }}
      >
        <label htmlFor="q" className="hint">
          Your question (please don&apos;t include names or personal details)
        </label>
        <textarea
          id="q"
          value={question}
          maxLength={MAX_CHARS}
          onChange={(e) => setQuestion(e.target.value)}
          onKeyDown={(e) => {
            if (e.key === "Enter" && !e.shiftKey) {
              e.preventDefault();
              submit(question);
            }
          }}
          placeholder="e.g. What does Regulation 18 say about staff training?"
        />
        <div className="ask-row">
          <span className="hint">
            {question.length}/{MAX_CHARS} · General information, not legal advice
          </span>
          <button className="primary" type="submit" disabled={loading || question.trim().length < 3}>
            {loading ? "Searching the guidance…" : "Ask"}
          </button>
        </div>
      </form>
      <div className="examples" aria-label="Example questions">
        {EXAMPLES.map((ex) => (
          <button
            key={ex}
            type="button"
            onClick={() => {
              setQuestion(ex);
              submit(ex);
            }}
          >
            {ex}
          </button>
        ))}
      </div>
      {error && (
        <p className="error" role="alert">
          {error}
        </p>
      )}
      {result && <AnswerView result={result} />}
    </>
  );
}
