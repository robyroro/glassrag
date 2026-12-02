import { useState } from "react";
import { Link, useNavigate } from "react-router";
import { useCancelEvalRun, useEvalRuns, useStartEvalRun } from "../api/evaluation";
import type { EvalRun } from "../api/types";
import { ErrorNotice } from "../components/ErrorNotice";
import { Skeleton } from "../components/Skeleton";
import { StatusBadge } from "../components/StatusBadge";
import {
  canRunAgain,
  compareOrder,
  evalLink,
  formatScore,
  isActive,
  maxK,
  paramSummary,
  plural,
  revisionChanges,
  STATUS_LABELS,
  STATUS_TONES,
} from "../lib/evaluation";
import { formatDateTime } from "../lib/format";
import { RunStartError } from "./RunStartError";

function Headline({ run, metric }: { run: EvalRun; metric: "ndcg" | "recall" }) {
  const k = maxK(run.params);
  return (
    <>
      <span className="mono">{formatScore(run.aggregates?.retrieval[`${metric}@${k}`])}</span>{" "}
      <span className="muted">@{k}</span>
    </>
  );
}

export function RunsTable({ collection, setId }: { collection: string; setId: string }) {
  const runs = useEvalRuns(collection, setId);
  const cancel = useCancelEvalRun(collection);
  const rerun = useStartEvalRun(collection, setId);
  const navigate = useNavigate();
  const [selected, setSelected] = useState<string[]>([]);

  let body;
  if (runs.isPending) {
    body = <Skeleton rows={3} />;
  } else if (runs.isError) {
    body = <ErrorNotice error={runs.error} onRetry={() => void runs.refetch()} />;
  } else if (runs.data.items.length === 0) {
    body = <p className="muted">No runs yet. Run the set to measure the collection as it is now.</p>;
  } else {
    const items = runs.data.items;
    const changed = revisionChanges(items);
    const chosen = items.filter((run) => selected.includes(run.id));
    const compare = () => {
      const [a, b] = chosen;
      if (a && b) {
        const { base, candidate } = compareOrder(a, b);
        void navigate(evalLink("/evaluation/compare", collection, { base: base.id, candidate: candidate.id }));
      }
    };
    const toggle = (id: string) =>
      setSelected((current) =>
        current.includes(id) ? current.filter((x) => x !== id) : [...current, id].slice(-2),
      );
    body = (
      <>
        <div className="table-actions">
          <button type="button" disabled={chosen.length !== 2} onClick={compare}>
            Compare
          </button>
          <span className="muted">
            {chosen.length === 2
              ? "Compares the older run (base) with the newer one."
              : "Select two finished runs to compare them."}
          </span>
        </div>
        <table className="data-table">
          <caption className="visually-hidden">Runs</caption>
          <thead>
            <tr>
              <th scope="col">
                <span className="visually-hidden">Select</span>
              </th>
              <th scope="col">Run</th>
              <th scope="col">Status</th>
              <th scope="col">Parameters</th>
              <th scope="col" className="num">
                nDCG
              </th>
              <th scope="col" className="num">
                Recall
              </th>
              <th scope="col" className="num">
                Contains answer
              </th>
              <th scope="col">
                <span className="visually-hidden">Actions</span>
              </th>
            </tr>
          </thead>
          <tbody>
            {items.map((run) => {
              const date = formatDateTime(run.created_at);
              const active = isActive(run.status);
              return (
                <tr key={run.id}>
                  <td>
                    <input
                      type="checkbox"
                      aria-label={`Select the run from ${date}`}
                      checked={selected.includes(run.id)}
                      disabled={active}
                      onChange={() => toggle(run.id)}
                    />
                  </td>
                  <td>
                    <Link to={evalLink(`/evaluation/runs/${encodeURIComponent(run.id)}`, collection)}>
                      {date}
                    </Link>
                  </td>
                  <td>
                    <div className="run-progress">
                      <StatusBadge tone={STATUS_TONES[run.status]}>{STATUS_LABELS[run.status]}</StatusBadge>
                      {active && (
                        <>
                          <progress
                            max={run.total || 1}
                            value={run.processed}
                            aria-label={`Progress of the run from ${date}`}
                          />
                          <span>
                            {run.processed} of {run.total}
                          </span>
                        </>
                      )}
                      {!active && run.errors > 0 && (
                        <span className="muted">{plural(run.errors, "failed question")}</span>
                      )}
                      {changed.has(run.id) && <StatusBadge tone="warning">Collection changed</StatusBadge>}
                    </div>
                  </td>
                  <td>{paramSummary(run.params)}</td>
                  <td className="num">
                    <Headline run={run} metric="ndcg" />
                  </td>
                  <td className="num">
                    <Headline run={run} metric="recall" />
                  </td>
                  <td className="num mono">
                    {run.params.answers ? formatScore(run.aggregates?.answers?.contains_answer) : "–"}
                  </td>
                  <td>
                    {active && (
                      <button
                        type="button"
                        className="ghost"
                        aria-label={`Cancel the run from ${date}`}
                        disabled={cancel.isPending}
                        onClick={() => cancel.mutate(run.id)}
                      >
                        Cancel
                      </button>
                    )}
                    {canRunAgain(run.status) && (
                      <button
                        type="button"
                        className="ghost"
                        aria-label={`Run again with the parameters of the run from ${date}`}
                        disabled={rerun.isPending}
                        onClick={() => rerun.mutate({ ...run.params })}
                      >
                        Run again
                      </button>
                    )}
                  </td>
                </tr>
              );
            })}
          </tbody>
        </table>
      </>
    );
  }

  return (
    <section aria-labelledby="runs-title">
      <h2 id="runs-title">Runs</h2>
      {cancel.isError && <ErrorNotice error={cancel.error} />}
      {rerun.isError && <RunStartError error={rerun.error} />}
      {body}
    </section>
  );
}
