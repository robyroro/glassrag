import { useRef, useState } from "react";
import { useSearchParams } from "react-router";
import type { ApiError } from "../api/errors";
import { EmptyState } from "../components/EmptyState";
import { ErrorNotice } from "../components/ErrorNotice";
import { useCollectionParam } from "../hooks/useCollectionParam";
import { addToHistory, clearHistory, readHistory } from "../lib/history";
import { defaultParams, paramsFromSearch, type PlaygroundParams } from "../lib/playgroundParams";
import { AnswerPane } from "../playground/AnswerPane";
import { EvidencePane } from "../playground/EvidencePane";
import "../playground/playground.css";
import { QueryBar } from "../playground/QueryBar";
import { QueryHistory } from "../playground/QueryHistory";
import { resolveEvidence, stepCitation } from "../playground/state";
import { TracePane } from "../playground/TracePane";
import { usePlayground } from "../playground/usePlayground";
import { useShortcuts } from "../playground/useShortcuts";

function RunError({ error, onRetrieval }: { error: ApiError; onRetrieval: () => void }) {
  if (error.code === "configuration_error") {
    return (
      <div role="alert" className="notice notice-error">
        <p className="notice-title">No generation model is configured, so answers are unavailable.</p>
        <p className="notice-meta">Run the same question as retrieval to see the evidence instead.</p>
        <button type="button" onClick={onRetrieval}>
          Run as retrieval
        </button>
      </div>
    );
  }
  return <ErrorNotice error={error} />;
}

export function PlaygroundPage() {
  const [collection] = useCollectionParam();
  const [searchParams] = useSearchParams();
  const { state, run, stop, select } = usePlayground();
  const [history, setHistory] = useState(readHistory);
  const [draft, setDraft] = useState<{ params: PlaygroundParams; version: number } | null>(null);
  const [last, setLast] = useState<PlaygroundParams | null>(null);
  const [preview, setPreview] = useState<number | null>(null);
  const questionRef = useRef<HTMLTextAreaElement>(null);

  useShortcuts({
    focusQuestion: () => questionRef.current?.focus(),
    previous: () => {
      const selection = stepCitation(state, -1);
      if (selection) {
        select(selection);
      }
    },
    next: () => {
      const selection = stepCitation(state, 1);
      if (selection) {
        select(selection);
      }
    },
  });

  if (!collection) {
    return (
      <>
        <h1>Playground</h1>
        <EmptyState title="Choose a collection">
          Pick the collection to query from the selector at the top of the page.
        </EmptyState>
      </>
    );
  }

  function start(params: PlaygroundParams) {
    setLast(params);
    setHistory(addToHistory(params));
    void run(params);
  }

  function rerun(params: PlaygroundParams) {
    setDraft((current) => ({ params, version: (current?.version ?? 0) + 1 }));
    start(params);
  }

  // A link such as an evaluation result's "Open in Playground" fills the query bar; nothing runs.
  const linked = paramsFromSearch(searchParams, collection);
  const initial =
    draft && draft.params.collection === collection ? draft.params : (linked ?? defaultParams(collection));
  const showError = state.error && (state.status === "error" || state.status === "incomplete");

  return (
    <>
      <div className="page-header">
        <h1>Playground</h1>
        <span className="page-summary">
          in <span className="mono">{collection}</span>
        </span>
      </div>
      <QueryBar
        key={`${collection}-${draft?.version ?? 0}-${linked?.question ?? ""}`}
        initial={initial}
        running={state.status === "running"}
        onRun={start}
        onStop={stop}
        questionRef={questionRef}
      />
      {showError && state.error && (
        <RunError
          error={state.error}
          onRetrieval={() => last && rerun({ ...last, kind: "retrieval" })}
        />
      )}
      <div className="playground-panes">
        <AnswerPane state={state} onSelect={select} onPreview={setPreview} />
        <EvidencePane evidence={resolveEvidence(state, preview)} />
        <TracePane state={state} />
      </div>
      <QueryHistory
        entries={history}
        collection={collection}
        onPick={rerun}
        onClear={() => {
          clearHistory();
          setHistory([]);
        }}
      />
    </>
  );
}
