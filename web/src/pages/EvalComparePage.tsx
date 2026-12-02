import { Link, useSearchParams } from "react-router";
import { useEvalComparison, useEvalRun, useEvalSet } from "../api/evaluation";
import type { EvalRun } from "../api/types";
import { EmptyState } from "../components/EmptyState";
import { ErrorNotice } from "../components/ErrorNotice";
import { Skeleton } from "../components/Skeleton";
import { CompareSections } from "../evaluation/CompareSections";
import "../evaluation/evaluation.css";
import { NeedCollection } from "../evaluation/NeedCollection";
import { useCollectionParam } from "../hooks/useCollectionParam";
import { evalLink, metricLabel, paramSummary, sharedQuestionMetrics } from "../lib/evaluation";
import { formatDateTime } from "../lib/format";

function RunRef({ collection, id, run }: { collection: string; id: string; run: EvalRun | undefined }) {
  return (
    <Link to={evalLink(`/evaluation/runs/${encodeURIComponent(id)}`, collection)}>
      {run ? `${formatDateTime(run.created_at)} (${paramSummary(run.params)})` : id}
    </Link>
  );
}

function CompareView({
  collection,
  baseId,
  candidateId,
  metric,
}: {
  collection: string;
  baseId: string;
  candidateId: string;
  metric: string | null;
}) {
  const [, setParams] = useSearchParams();
  const comparison = useEvalComparison(collection, baseId, candidateId, metric);
  const base = useEvalRun(collection, baseId);
  const candidate = useEvalRun(collection, candidateId);
  const set = useEvalSet(collection, base.data?.set_id ?? "", base.isSuccess);
  const options = base.data && candidate.data ? sharedQuestionMetrics(base.data.params, candidate.data.params) : [];
  const current = comparison.data?.metric ?? metric ?? "";
  if (current && !options.includes(current)) {
    options.unshift(current);
  }

  function chooseMetric(value: string) {
    setParams((params) => {
      const next = new URLSearchParams(params);
      next.set("metric", value);
      return next;
    });
  }

  let body;
  if (comparison.isPending) {
    body = <Skeleton rows={6} />;
  } else if (comparison.isError) {
    body = <ErrorNotice error={comparison.error} onRetry={() => void comparison.refetch()} />;
  } else {
    body = <CompareSections comparison={comparison.data} />;
  }

  return (
    <>
      <nav aria-label="Breadcrumb" className="breadcrumb">
        <Link to={evalLink("/evaluation", collection)}>Evaluation</Link>
        {set.data && (
          <>
            {" / "}
            <Link to={evalLink(`/evaluation/sets/${encodeURIComponent(set.data.id)}`, collection)}>
              {set.data.name}
            </Link>
          </>
        )}
      </nav>
      <div className="page-header">
        <h1>Compare runs</h1>
      </div>
      <dl className="meta-list">
        <dt>Base</dt>
        <dd>
          <RunRef collection={collection} id={baseId} run={base.data} />
        </dd>
        <dt>Candidate</dt>
        <dd>
          <RunRef collection={collection} id={candidateId} run={candidate.data} />
        </dd>
      </dl>
      {options.length > 0 && (
        <p className="check-row">
          <label htmlFor="compare-metric">Classify questions by</label>
          <select id="compare-metric" value={current} onChange={(event) => chooseMetric(event.target.value)}>
            {options.map((name) => (
              <option key={name} value={name}>
                {metricLabel(name)}
              </option>
            ))}
          </select>
        </p>
      )}
      {body}
    </>
  );
}

export function EvalComparePage() {
  const [collection] = useCollectionParam();
  const [params] = useSearchParams();
  const base = params.get("base");
  const candidate = params.get("candidate");
  if (!collection) {
    return <NeedCollection title="Compare runs" />;
  }
  if (!base || !candidate) {
    return (
      <>
        <h1>Compare runs</h1>
        <EmptyState title="Choose two runs">
          Open an evaluation set, select two finished runs and choose Compare.
        </EmptyState>
      </>
    );
  }
  return (
    <CompareView collection={collection} baseId={base} candidateId={candidate} metric={params.get("metric")} />
  );
}
