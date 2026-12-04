import type { ApiError } from "../api/errors";
import type { Answer, AssembledContext, RetrievalResult, SourceLocation } from "../api/types";
import type { QueryKind } from "../lib/playgroundParams";

export type RunStatus = "idle" | "running" | "done" | "stopped" | "incomplete" | "error";
export type Selection = { type: "hit"; rank: number } | { type: "citation"; marker: number };

export interface PlaygroundState {
  status: RunStatus;
  kind: QueryKind | null;
  retrieval: RetrievalResult | null;
  context: AssembledContext | null;
  text: string;
  answer: Answer | null;
  error: ApiError | null;
  selected: Selection | null;
}

export type PlaygroundAction =
  | { type: "start"; kind: QueryKind }
  | { type: "retrieval"; result: RetrievalResult }
  | { type: "context"; context: AssembledContext }
  | { type: "delta"; text: string }
  | { type: "answer"; answer: Answer }
  | { type: "failed"; error: ApiError }
  | { type: "interrupted"; error: ApiError | null }
  | { type: "stopped" }
  | { type: "select"; selection: Selection };

export const initialState: PlaygroundState = {
  status: "idle",
  kind: null,
  retrieval: null,
  context: null,
  text: "",
  answer: null,
  error: null,
  selected: null,
};

export function playgroundReducer(state: PlaygroundState, action: PlaygroundAction): PlaygroundState {
  switch (action.type) {
    case "start":
      return { ...initialState, status: "running", kind: action.kind };
    case "retrieval": {
      if (state.kind !== "retrieval") {
        return { ...state, retrieval: action.result };
      }
      const first = action.result.hits[0];
      return {
        ...state,
        status: "done",
        retrieval: action.result,
        selected: first ? { type: "hit", rank: first.rank } : null,
      };
    }
    case "context":
      return { ...state, context: action.context };
    case "delta":
      return { ...state, text: state.text + action.text };
    case "answer": {
      const first = action.answer.citations[0];
      return {
        ...state,
        status: "done",
        answer: action.answer,
        text: action.answer.text,
        retrieval: action.answer.retrieval,
        context: action.answer.context,
        selected: first ? { type: "citation", marker: first.marker } : null,
      };
    }
    case "failed":
      return { ...state, status: "error", error: action.error };
    case "interrupted":
      return { ...state, status: "incomplete", error: action.error };
    case "stopped":
      return state.status === "running" ? { ...state, status: "stopped" } : state;
    case "select":
      return { ...state, selected: action.selection };
  }
}

/** The next or previous citation, wrapping around; null when the answer has none. */
export function stepCitation(state: PlaygroundState, direction: 1 | -1): Selection | null {
  const markers = state.answer?.citations.map((c) => c.marker) ?? [];
  if (markers.length === 0) {
    return null;
  }
  const current = state.selected?.type === "citation" ? markers.indexOf(state.selected.marker) : -1;
  const index =
    current === -1
      ? direction === 1
        ? 0
        : markers.length - 1
      : (current + direction + markers.length) % markers.length;
  const marker = markers[index];
  return marker === undefined ? null : { type: "citation", marker };
}

export interface Evidence {
  marker: number | null;
  title: string;
  text: string;
  excerpt: string | null;
  location: SourceLocation;
  rank: number;
  score: number;
  scoreKind: string;
  lexicalSupport: number | null;
  entailment: number | null;
  contradiction: number | null;
  entailed: boolean | null;
}

/** What the Evidence pane shows: the previewed marker, else the selection. */
export function resolveEvidence(state: PlaygroundState, previewMarker: number | null = null): Evidence | null {
  const selection: Selection | null =
    previewMarker !== null ? { type: "citation", marker: previewMarker } : state.selected;
  if (!selection) {
    return null;
  }
  if (selection.type === "citation") {
    const citation = state.answer?.citations.find((c) => c.marker === selection.marker);
    if (!citation) {
      return null;
    }
    const item = state.answer?.context.items.find((i) => i.chunk.id === citation.chunk_id);
    return {
      marker: citation.marker,
      title: citation.document_title,
      text: item?.text ?? citation.excerpt,
      excerpt: citation.excerpt,
      location: citation.location,
      rank: citation.retrieval_rank,
      score: citation.retrieval_score,
      scoreKind: citation.score_kind,
      lexicalSupport: citation.lexical_support,
      entailment: citation.entailment ?? null,
      contradiction: citation.contradiction ?? null,
      entailed: citation.entailed ?? null,
    };
  }
  const hit = state.retrieval?.hits.find((h) => h.rank === selection.rank);
  if (!hit) {
    return null;
  }
  return {
    marker: null,
    title: hit.chunk.metadata.document_title,
    text: hit.chunk.text,
    excerpt: null,
    location: hit.chunk.metadata.location,
    rank: hit.rank,
    score: hit.score,
    scoreKind: hit.score_kind,
    lexicalSupport: null,
    entailment: null,
    contradiction: null,
    entailed: null,
  };
}
