import { Skeleton } from "../components/Skeleton";
import { StatusBadge } from "../components/StatusBadge";
import { splitAnswer } from "../lib/answerText";
import type { PlaygroundState, Selection } from "./state";

function AnswerStatus({ state }: { state: PlaygroundState }) {
  if (state.status === "running") {
    return <StatusBadge tone="neutral">Generating…</StatusBadge>;
  }
  if (state.status === "incomplete") {
    return <StatusBadge tone="warning">Incomplete</StatusBadge>;
  }
  if (state.status === "stopped") {
    return <StatusBadge tone="neutral">Stopped</StatusBadge>;
  }
  switch (state.answer?.status) {
    case "answered":
      return <StatusBadge tone="success">Answered</StatusBadge>;
    case "unsupported":
      return (
        <StatusBadge tone="warning">Unsupported: no valid citations, treat it as unverified</StatusBadge>
      );
    case "abstained":
      return <StatusBadge tone="neutral">Abstained</StatusBadge>;
    default:
      return null;
  }
}

function AnswerText({
  state,
  onSelect,
  onPreview,
}: {
  state: PlaygroundState;
  onSelect: (selection: Selection) => void;
  onPreview: (marker: number | null) => void;
}) {
  const valid = new Set(state.answer?.citations.map((c) => c.marker) ?? []);
  const selected = state.selected?.type === "citation" ? state.selected.marker : null;
  return (
    <p className="answer-text">
      {splitAnswer(state.text).map((segment, i) =>
        segment.kind === "text" ? (
          <span key={i}>{segment.text}</span>
        ) : valid.has(segment.marker) ? (
          <button
            key={i}
            type="button"
            className="cite"
            aria-label={`Citation ${segment.marker}`}
            aria-pressed={selected === segment.marker}
            onClick={() => onSelect({ type: "citation", marker: segment.marker })}
            onMouseEnter={() => onPreview(segment.marker)}
            onMouseLeave={() => onPreview(null)}
            onFocus={() => onPreview(segment.marker)}
            onBlur={() => onPreview(null)}
          >
            {segment.marker}
          </button>
        ) : (
          <span key={i}>[{segment.marker}]</span>
        ),
      )}
    </p>
  );
}

function HitList({ state, onSelect }: { state: PlaygroundState; onSelect: (s: Selection) => void }) {
  const hits = state.retrieval?.hits ?? [];
  if (hits.length === 0) {
    return <p className="hint">No chunks matched. Try other words, another mode or fewer filters.</p>;
  }
  const selected = state.selected?.type === "hit" ? state.selected.rank : null;
  return (
    <ol className="hit-list" aria-label="Retrieved chunks">
      {hits.map((hit) => (
        <li key={hit.chunk.id}>
          <button
            type="button"
            aria-pressed={selected === hit.rank}
            onClick={() => onSelect({ type: "hit", rank: hit.rank })}
          >
            <span className="mono">
              #{hit.rank} · {hit.score.toFixed(3)} {hit.score_kind}
            </span>
            <span className="hit-title">{hit.chunk.metadata.document_title}</span>
            <span className="hit-snippet">{hit.chunk.text.slice(0, 160)}</span>
          </button>
        </li>
      ))}
    </ol>
  );
}

export function AnswerPane({
  state,
  onSelect,
  onPreview,
}: {
  state: PlaygroundState;
  onSelect: (selection: Selection) => void;
  onPreview: (marker: number | null) => void;
}) {
  const retrievalMode = state.kind === "retrieval";
  const title = retrievalMode ? "Results" : "Answer";
  let body;
  if (state.kind === null) {
    body = <p className="hint">Ask a question to see the answer and its citations here.</p>;
  } else if (retrievalMode) {
    body = state.status === "running" ? <Skeleton rows={4} /> : <HitList state={state} onSelect={onSelect} />;
  } else if (state.status === "running" && !state.text) {
    body = <Skeleton rows={3} />;
  } else {
    body = (
      <>
        <AnswerText state={state} onSelect={onSelect} onPreview={onPreview} />
        {state.answer?.abstain_reason && <p className="hint">{state.answer.abstain_reason}</p>}
        {state.answer && state.answer.invalid_citation_markers.length > 0 && (
          <p className="hint">
            Ignored markers that cite nothing in the context:{" "}
            {state.answer.invalid_citation_markers.map((m) => `[${m}]`).join(" ")}
          </p>
        )}
      </>
    );
  }
  return (
    <section className="pane" aria-labelledby="answer-title">
      <div className="pane-header">
        <h2 id="answer-title">{title}</h2>
        {!retrievalMode && <AnswerStatus state={state} />}
      </div>
      {body}
    </section>
  );
}
