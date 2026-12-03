import { useState, type FormEvent, type KeyboardEvent, type RefObject } from "react";
import type { RetrievalModeValue } from "../api/types";
import { parseFilters, type PlaygroundParams, type QueryKind } from "../lib/playgroundParams";

function toNumber(text: string): number | null {
  const value = Number(text);
  return text.trim() === "" || Number.isNaN(value) ? null : value;
}

function fromNumber(value: number | null): string {
  return value === null ? "" : String(value);
}

export function QueryBar({
  initial,
  running,
  onRun,
  onStop,
  questionRef,
}: {
  initial: PlaygroundParams;
  running: boolean;
  onRun: (params: PlaygroundParams) => void;
  onStop: () => void;
  questionRef: RefObject<HTMLTextAreaElement | null>;
}) {
  const [question, setQuestion] = useState(initial.question);
  const [kind, setKind] = useState<QueryKind>(initial.kind);
  const [mode, setMode] = useState<RetrievalModeValue>(initial.mode);
  const [topK, setTopK] = useState(fromNumber(initial.topK));
  const [rerank, setRerank] = useState(initial.rerank === null ? "default" : initial.rerank ? "on" : "off");
  const [candidateK, setCandidateK] = useState(fromNumber(initial.candidateK));
  const [budget, setBudget] = useState(fromNumber(initial.budgetTokens));
  const [temperature, setTemperature] = useState(fromNumber(initial.temperature));
  const [filtersText, setFiltersText] = useState(initial.filters ? JSON.stringify(initial.filters) : "");
  const [error, setError] = useState<string | null>(null);

  function submit(event?: FormEvent) {
    event?.preventDefault();
    if (!question.trim()) {
      setError("Enter a question.");
      return;
    }
    const { filters, error: filterError } = parseFilters(filtersText);
    if (filterError) {
      setError(filterError);
      return;
    }
    setError(null);
    onRun({
      kind,
      question: question.trim(),
      collection: initial.collection,
      mode,
      topK: toNumber(topK),
      rerank: rerank === "default" ? null : rerank === "on",
      candidateK: kind === "retrieval" ? toNumber(candidateK) : null,
      budgetTokens: kind === "answer" ? toNumber(budget) : null,
      temperature: kind === "answer" ? toNumber(temperature) : null,
      filters,
    });
  }

  function onQuestionKeyDown(event: KeyboardEvent<HTMLTextAreaElement>) {
    if ((event.ctrlKey || event.metaKey) && event.key === "Enter") {
      event.preventDefault();
      submit();
    }
  }

  return (
    <form className="query-bar" onSubmit={submit}>
      <label htmlFor="question">Question</label>
      <textarea
        id="question"
        ref={questionRef}
        value={question}
        placeholder="How are API keys rotated?"
        aria-invalid={error === "Enter a question." ? true : undefined}
        onChange={(event) => setQuestion(event.target.value)}
        onKeyDown={onQuestionKeyDown}
      />
      <div className="query-options">
        <fieldset>
          <legend>Type</legend>
          <label>
            <input type="radio" name="kind" checked={kind === "answer"} onChange={() => setKind("answer")} />
            Answer
          </label>
          <label>
            <input
              type="radio"
              name="kind"
              checked={kind === "retrieval"}
              onChange={() => setKind("retrieval")}
            />
            Retrieval
          </label>
        </fieldset>
        {/* Explicit htmlFor/id: a label wrapping a <select> would include the option texts in
            its accessible name. */}
        <span className="field">
          <label htmlFor="retrieval-mode">Retrieval mode</label>
          <select
            id="retrieval-mode"
            value={mode}
            onChange={(event) => setMode(event.target.value as RetrievalModeValue)}
          >
            <option value="hybrid">Hybrid</option>
            <option value="dense">Dense</option>
            <option value="sparse">Sparse (BM25)</option>
            <option value="auto">Auto (routed per query)</option>
          </select>
        </span>
        <span className="field">
          <label htmlFor="top-k">Results</label>
          <input
            id="top-k"
            type="number"
            min={1}
            max={200}
            placeholder="auto"
            value={topK}
            onChange={(event) => setTopK(event.target.value)}
          />
        </span>
        <span className="field">
          <label htmlFor="rerank">Rerank</label>
          <select id="rerank" value={rerank} onChange={(event) => setRerank(event.target.value)}>
            <option value="default">Server default</option>
            <option value="on">On</option>
            <option value="off">Off</option>
          </select>
        </span>
      </div>
      <details>
        <summary>Advanced</summary>
        <div className="query-advanced">
          {kind === "retrieval" ? (
            <span className="field">
              <label htmlFor="candidate-k">Candidates per retriever</label>
              <input
                id="candidate-k"
                type="number"
                min={1}
                max={1000}
                placeholder="auto"
                value={candidateK}
                onChange={(event) => setCandidateK(event.target.value)}
              />
            </span>
          ) : (
            <>
              <span className="field">
                <label htmlFor="budget">Context budget (tokens)</label>
                <input
                  id="budget"
                  type="number"
                  min={64}
                  max={200000}
                  placeholder="auto"
                  value={budget}
                  onChange={(event) => setBudget(event.target.value)}
                />
              </span>
              <span className="field">
                <label htmlFor="temperature">Temperature</label>
                <input
                  id="temperature"
                  type="number"
                  min={0}
                  max={2}
                  step={0.1}
                  placeholder="auto"
                  value={temperature}
                  onChange={(event) => setTemperature(event.target.value)}
                />
              </span>
            </>
          )}
          <label htmlFor="filters">Metadata filters (JSON)</label>
          <textarea
            id="filters"
            value={filtersText}
            placeholder='{"team": "net"}'
            spellCheck={false}
            onChange={(event) => setFiltersText(event.target.value)}
          />
        </div>
      </details>
      {error && (
        <p role="alert" className="field-error">
          {error}
        </p>
      )}
      <div className="query-actions">
        <button type="submit" className="primary" aria-keyshortcuts="Control+Enter">
          Run
        </button>
        {running && (
          <button type="button" onClick={onStop}>
            Stop
          </button>
        )}
        <span className="hint">Ctrl+Enter runs · / focuses the question · [ and ] move between citations</span>
      </div>
    </form>
  );
}
