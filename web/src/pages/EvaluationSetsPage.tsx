import { Fragment, useState } from "react";
import { Link } from "react-router";
import { useDeleteEvalSet, useEvalSets } from "../api/evaluation";
import type { EvalRun } from "../api/types";
import { ConfirmByName } from "../components/ConfirmByName";
import { EmptyState } from "../components/EmptyState";
import { ErrorNotice } from "../components/ErrorNotice";
import { Skeleton } from "../components/Skeleton";
import { StatusBadge } from "../components/StatusBadge";
import "../evaluation/evaluation.css";
import { NeedCollection } from "../evaluation/NeedCollection";
import { SetExamples } from "../evaluation/SetExamples";
import { UploadSetForm } from "../evaluation/UploadSetForm";
import { useCollectionParam } from "../hooks/useCollectionParam";
import {
  evalLink,
  formatScore,
  headlineMetric,
  headlineValue,
  metricLabel,
  STATUS_LABELS,
  STATUS_TONES,
} from "../lib/evaluation";
import { formatCount, formatDateTime } from "../lib/format";

function LatestRun({ run }: { run: EvalRun | null }) {
  if (!run) {
    return <span className="muted">No runs yet</span>;
  }
  return (
    <>
      <StatusBadge tone={STATUS_TONES[run.status]}>{STATUS_LABELS[run.status]}</StatusBadge>{" "}
      <span className="mono">
        {metricLabel(headlineMetric(run.params))} {formatScore(headlineValue(run))}
      </span>{" "}
      <span className="muted">{formatDateTime(run.created_at)}</span>
    </>
  );
}

function SetList({ collection }: { collection: string }) {
  const sets = useEvalSets(collection);
  const remove = useDeleteEvalSet(collection);
  const [deleting, setDeleting] = useState<string | null>(null);

  if (sets.isPending) {
    return <Skeleton rows={4} />;
  }
  if (sets.isError) {
    return <ErrorNotice error={sets.error} onRetry={() => void sets.refetch()} />;
  }
  if (sets.data.items.length === 0) {
    return (
      <EmptyState title="Upload your first evaluation set" action={<SetExamples />}>
        A set is a file of questions with the documents that should come back. Runs measure how
        well the collection finds them, and comparing runs shows what a change did.
      </EmptyState>
    );
  }
  return (
    <>
      {remove.isError && <ErrorNotice error={remove.error} />}
      <table className="data-table">
        <caption className="visually-hidden">Evaluation sets</caption>
        <thead>
          <tr>
            <th scope="col">Name</th>
            <th scope="col" className="num">
              Questions
            </th>
            <th scope="col">Latest run</th>
            <th scope="col">Created</th>
            <th scope="col">
              <span className="visually-hidden">Actions</span>
            </th>
          </tr>
        </thead>
        <tbody>
          {sets.data.items.map((set) => (
            <Fragment key={set.id}>
              <tr>
                <td>
                  <Link to={evalLink(`/evaluation/sets/${encodeURIComponent(set.id)}`, collection)}>
                    {set.name}
                  </Link>
                  {set.description && <div className="muted">{set.description}</div>}
                </td>
                <td className="num">{formatCount(set.item_count)}</td>
                <td>
                  <LatestRun run={set.latest_run} />
                </td>
                <td>{formatDateTime(set.created_at)}</td>
                <td>
                  <button
                    type="button"
                    className="ghost"
                    aria-label={`Delete ${set.name}`}
                    onClick={() => {
                      remove.reset();
                      setDeleting(set.id);
                    }}
                  >
                    Delete
                  </button>
                </td>
              </tr>
              {deleting === set.id && (
                <tr>
                  <td colSpan={5}>
                    <ConfirmByName
                      name={set.name}
                      action="Delete set"
                      consequence={`Deleting ${set.name} removes the set, its runs and their results.`}
                      pending={remove.isPending}
                      onConfirm={() => remove.mutate(set.id, { onSuccess: () => setDeleting(null) })}
                      onCancel={() => setDeleting(null)}
                    />
                  </td>
                </tr>
              )}
            </Fragment>
          ))}
        </tbody>
      </table>
    </>
  );
}

export function EvaluationSetsPage() {
  const [collection] = useCollectionParam();
  if (!collection) {
    return <NeedCollection title="Evaluation" />;
  }
  return (
    <>
      <div className="page-header">
        <h1>Evaluation</h1>
        <span className="page-summary">
          in <span className="mono">{collection}</span>
        </span>
      </div>
      <UploadSetForm collection={collection} />
      <SetList collection={collection} />
    </>
  );
}
