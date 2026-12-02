import { useNavigate } from "react-router";
import { useCancelEvalRun, useStartEvalRun } from "../api/evaluation";
import type { EvalAggregates, EvalAnswerSummary, EvalRun, EvalRunParams, LatencySummary } from "../api/types";
import { ErrorNotice } from "../components/ErrorNotice";
import { StatusBadge } from "../components/StatusBadge";
import {
  ANSWER_METRICS,
  canRunAgain,
  evalLink,
  formatScore,
  isActive,
  metricLabel,
  paramSummary,
  plural,
  RETRIEVAL_LABELS,
  RETRIEVAL_METRICS,
  runStatusText,
  STATUS_LABELS,
  STATUS_TONES,
} from "../lib/evaluation";
import { formatCount, formatMs } from "../lib/format";
import { RunStartError } from "./RunStartError";

function statusNotes(run: EvalRun): string[] {
  const notes: string[] = [];
  if (run.status === "interrupted") {
    notes.push("The server stopped while the run was in progress.");
  }
  if (run.status === "failed" && run.error) {
    notes.push(`The run failed: ${run.error.message}`);
  }
  if (run.aggregates?.partial) {
    notes.push(`Aggregates cover the ${plural(run.processed, "question")} processed.`);
  }
  if (!isActive(run.status) && run.errors > 0 && run.status !== "failed") {
    notes.push(
      `${plural(run.errors, "question")} failed and ${run.errors === 1 ? "is" : "are"} left out of the aggregates.`,
    );
  }
  return notes;
}

export function RunStatus({ collection, run }: { collection: string; run: EvalRun }) {
  const cancel = useCancelEvalRun(collection);
  const rerun = useStartEvalRun(collection, run.set_id);
  const navigate = useNavigate();
  const active = isActive(run.status);

  function runAgain() {
    rerun.mutate(
      { ...run.params },
      {
        onSuccess: (next) =>
          void navigate(evalLink(`/evaluation/runs/${encodeURIComponent(next.id)}`, collection)),
      },
    );
  }

  return (
    <section aria-labelledby="run-status-title">
      <h2 id="run-status-title" className="visually-hidden">
        Status
      </h2>
      <div className="run-progress" aria-live="polite">
        <StatusBadge tone={STATUS_TONES[run.status]}>{STATUS_LABELS[run.status]}</StatusBadge>
        <span>{runStatusText(run)}</span>
        {active && <progress max={run.total || 1} value={run.processed} aria-label="Run progress" />}
        {active && (
          <button type="button" disabled={cancel.isPending} onClick={() => cancel.mutate(run.id)}>
            Cancel run
          </button>
        )}
        {canRunAgain(run.status) && (
          <button type="button" disabled={rerun.isPending} onClick={runAgain}>
            Run again with the same parameters
          </button>
        )}
      </div>
      {statusNotes(run).map((note) => (
        <p key={note} className="muted">
          {note}
        </p>
      ))}
      {cancel.isError && <ErrorNotice error={cancel.error} />}
      {rerun.isError && <RunStartError error={rerun.error} />}
    </section>
  );
}

function MetricTable({ retrieval, kValues }: { retrieval: Record<string, number>; kValues: number[] }) {
  return (
    <table className="data-table metric-table">
      <caption className="visually-hidden">Retrieval metrics by cut-off</caption>
      <thead>
        <tr>
          <th scope="col">Metric</th>
          {kValues.map((k) => (
            <th key={k} scope="col" className="num">
              k = {k}
            </th>
          ))}
        </tr>
      </thead>
      <tbody>
        {RETRIEVAL_METRICS.map((metric) => (
          <tr key={metric}>
            <th scope="row">{RETRIEVAL_LABELS[metric]}</th>
            {kValues.map((k) => (
              <td key={k} className="num mono">
                {formatScore(retrieval[`${metric}@${k}`])}
              </td>
            ))}
          </tr>
        ))}
      </tbody>
    </table>
  );
}

function ms(value: number | undefined): string {
  return value === undefined ? "–" : formatMs(value);
}

function LatencyTable({
  latency,
  generation,
}: {
  latency: Record<string, LatencySummary>;
  generation: LatencySummary | undefined;
}) {
  const total = latency.retrieval_total;
  const rows: Array<[string, LatencySummary]> = [
    ...(total ? [["Retrieval, total", total] as [string, LatencySummary]] : []),
    ...Object.entries(latency).filter(([name]) => name !== "retrieval_total"),
  ];
  if (generation && Object.keys(generation).length > 0) {
    rows.push(["Generation", generation]);
  }
  if (rows.length === 0) {
    return <p className="muted">No latency was recorded.</p>;
  }
  return (
    <table className="data-table metric-table">
      <caption className="visually-hidden">Latency by stage</caption>
      <thead>
        <tr>
          <th scope="col">Stage</th>
          <th scope="col" className="num">
            Mean
          </th>
          <th scope="col" className="num">
            p50
          </th>
          <th scope="col" className="num">
            p95
          </th>
        </tr>
      </thead>
      <tbody>
        {rows.map(([name, summary]) => (
          <tr key={name}>
            <th scope="row">{name}</th>
            <td className="num mono">{ms(summary.mean_ms)}</td>
            <td className="num mono">{ms(summary.p50_ms)}</td>
            <td className="num mono">{ms(summary.p95_ms)}</td>
          </tr>
        ))}
      </tbody>
    </table>
  );
}

function AnswerMetrics({ summary }: { summary: EvalAnswerSummary }) {
  return (
    <section aria-labelledby="answers-title">
      <h2 id="answers-title">Answer metrics</h2>
      <p className="muted">
        {plural(summary.answers, "answer")}. {summary.scored_answers} of {summary.answerable}{" "}
        answerable questions have reference answers to score against. Tokens:{" "}
        {formatCount(summary.prompt_tokens)} prompt, {formatCount(summary.completion_tokens)} completion.
      </p>
      <table className="details-table">
        <caption className="visually-hidden">Answer metrics</caption>
        <tbody>
          {ANSWER_METRICS.map((name) => (
            <tr key={name}>
              <th scope="row">{metricLabel(name)}</th>
              <td className="mono">{formatScore(summary[name])}</td>
            </tr>
          ))}
        </tbody>
      </table>
    </section>
  );
}

export function RunMetrics({ run, aggregates }: { run: EvalRun; aggregates: EvalAggregates }) {
  return (
    <>
      <section aria-labelledby="retrieval-title">
        <h2 id="retrieval-title">Retrieval metrics</h2>
        {aggregates.judged === 0 ? (
          <p className="muted">
            No processed question has judged documents, so retrieval metrics were not computed.
          </p>
        ) : (
          <>
            <p className="muted">
              Means over {plural(aggregates.judged, "judged question")}, from documents ranked by
              their best chunk.
            </p>
            <MetricTable retrieval={aggregates.retrieval} kValues={run.params.k_values} />
          </>
        )}
      </section>
      <section aria-labelledby="latency-title">
        <h2 id="latency-title">Latency</h2>
        <LatencyTable latency={aggregates.latency} generation={aggregates.answers?.generation_latency} />
      </section>
      {aggregates.answers && <AnswerMetrics summary={aggregates.answers} />}
    </>
  );
}

function answerOptions(p: EvalRunParams): string {
  const options: Array<[string, number | null]> = [
    ["chunks", p.top_k],
    ["context budget", p.budget_tokens],
    ["temperature", p.temperature],
    ["token limit", p.max_tokens],
  ];
  const set = options.filter(([, value]) => value !== null).map(([label, value]) => `${label} ${value}`);
  return set.length > 0 ? set.join(" · ") : "server defaults";
}

export function RunSetup({ run }: { run: EvalRun }) {
  const s = run.snapshot;
  const p = run.params;
  return (
    <section aria-labelledby="setup-title">
      <h2 id="setup-title">Snapshot and parameters</h2>
      {s ? (
        <dl className="meta-list">
          <dt>Collection revision</dt>
          <dd className="mono">{s.collection_revision}</dd>
          <dt>Documents</dt>
          <dd>{formatCount(s.documents)}</dd>
          <dt>Chunks</dt>
          <dd>{formatCount(s.chunks)}</dd>
          <dt>Embedding model</dt>
          <dd className="mono">
            {s.embedding.provider}:{s.embedding.model}
          </dd>
          <dt>Reranker</dt>
          <dd className="mono">{s.reranker ?? "none"}</dd>
          <dt>Generation model</dt>
          <dd className="mono">{s.generation ? `${s.generation.provider}:${s.generation.model}` : "none"}</dd>
          <dt>rag-engine</dt>
          <dd className="mono">{s.rag_engine}</dd>
        </dl>
      ) : (
        <p className="muted">The snapshot is taken when the run starts.</p>
      )}
      <dl className="meta-list">
        <dt>Parameters</dt>
        <dd>{paramSummary(p)}</dd>
        {p.filters && (
          <>
            <dt>Metadata filters</dt>
            <dd className="mono">{JSON.stringify(p.filters)}</dd>
          </>
        )}
        {p.answers && (
          <>
            <dt>Answer options</dt>
            <dd>{answerOptions(p)}</dd>
          </>
        )}
      </dl>
    </section>
  );
}
