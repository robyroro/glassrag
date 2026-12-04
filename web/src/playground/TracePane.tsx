import type { DropReason } from "../api/types";
import { StatusBadge } from "../components/StatusBadge";
import { formatCount, formatMs } from "../lib/format";
import type { PlaygroundState } from "./state";

const DROP_REASONS: Record<DropReason, string> = {
  below_min_score: "Below the minimum score",
  duplicate: "Duplicate",
  document_cap: "Too many from one document",
  budget: "Over the token budget",
};

export function TracePane({ state }: { state: PlaygroundState }) {
  const trace = state.retrieval?.trace;
  const context = state.context;
  const generation = state.answer?.generation;
  const routing = trace?.stages.find((stage) => stage.name === "routing");
  const depth = trace?.stages.find((stage) => stage.name === "adaptive_depth");
  const multi = trace?.stages.find((stage) => stage.name === "multi_step");
  const rounds = (multi?.detail.rounds ?? []) as { query: string; new_hits: number }[];
  return (
    <section className="pane" aria-labelledby="trace-title">
      <div className="pane-header">
        <h2 id="trace-title">Trace</h2>
      </div>
      {!trace ? (
        <p className="hint">Run a query to see how it was retrieved.</p>
      ) : (
        <>
          <p>
            {formatMs(trace.total_latency_ms)} · <span className="mono">{trace.mode}</span>
          </p>
          {trace.processed_query !== trace.original_query && (
            <p className="hint">
              Searched for <code className="mono">{trace.processed_query}</code>
            </p>
          )}
          {routing && (
            <p className="hint">
              Routed to <span className="mono">{String(routing.detail.chosen)}</span>:{" "}
              {String(routing.detail.reason)}
            </p>
          )}
          {depth && (
            <p className="hint">
              Adaptive depth kept {String(depth.detail.kept)} of {String(depth.detail.top_k)} hits
              (signal: <span className="mono">{String(depth.detail.signal)}</span>)
            </p>
          )}
          {multi && rounds.length < 2 && (
            <p className="hint">
              Multi-step retrieval stopped after one round (
              <span className="mono">{String(multi.detail.stop_reason)}</span>)
            </p>
          )}
          {multi && rounds.length > 1 && (
            <>
              <p className="hint">
                Multi-step retrieval: {rounds.length} rounds (stopped:{" "}
                <span className="mono">{String(multi.detail.stop_reason)}</span>)
              </p>
              <ol className="trace-rounds" aria-label="Follow-up queries">
                {rounds.slice(1).map((round) => (
                  <li key={round.query}>
                    <code className="mono">{round.query}</code> · {round.new_hits} new
                  </li>
                ))}
              </ol>
            </>
          )}
          {trace.warnings.length > 0 && (
            <ul className="trace-warnings">
              {trace.warnings.map((warning) => (
                <li key={warning}>
                  <StatusBadge tone="warning">Warning</StatusBadge> {warning}
                </li>
              ))}
            </ul>
          )}
          <table className="data-table compact">
            <caption className="visually-hidden">Retrieval stages</caption>
            <thead>
              <tr>
                <th scope="col">Stage</th>
                <th scope="col">Score</th>
                <th scope="col" className="num">
                  Candidates
                </th>
                <th scope="col" className="num">
                  Latency
                </th>
              </tr>
            </thead>
            <tbody>
              {trace.stages.map((stage) => (
                <tr key={stage.name}>
                  <td className="mono">{stage.name}</td>
                  <td className="mono">{stage.score_kind ?? ""}</td>
                  <td className="num">{formatCount(stage.candidates.length)}</td>
                  <td className="num">{formatMs(stage.latency_ms)}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </>
      )}
      {context && (
        <>
          <h3>Context</h3>
          <p>
            {formatCount(context.token_count)} of {formatCount(context.budget_tokens)} tokens ·{" "}
            {context.items.length} {context.items.length === 1 ? "chunk" : "chunks"}
          </p>
          {context.dropped.length > 0 && (
            <table className="data-table compact">
              <caption className="visually-hidden">Dropped from context</caption>
              <thead>
                <tr>
                  <th scope="col">Chunk</th>
                  <th scope="col" className="num">
                    Rank
                  </th>
                  <th scope="col">Reason</th>
                </tr>
              </thead>
              <tbody>
                {context.dropped.map((d) => (
                  <tr key={d.chunk_id}>
                    <td className="mono">{d.chunk_id.slice(0, 12)}</td>
                    <td className="num">{d.retrieval_rank}</td>
                    <td>{DROP_REASONS[d.reason]}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          )}
        </>
      )}
      {generation && (
        <p className="hint">
          Generated by{" "}
          <span className="mono">
            {generation.provider}:{generation.model}
          </span>{" "}
          in {formatMs(generation.latency_ms)}
        </p>
      )}
    </section>
  );
}
