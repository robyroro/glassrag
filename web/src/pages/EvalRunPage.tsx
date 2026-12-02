import { Link, useParams } from "react-router";
import { useEvalRun, useEvalSet } from "../api/evaluation";
import { ErrorNotice } from "../components/ErrorNotice";
import { Skeleton } from "../components/Skeleton";
import "../evaluation/evaluation.css";
import { NeedCollection } from "../evaluation/NeedCollection";
import { ResultsSection } from "../evaluation/ResultsSection";
import { RunMetrics, RunSetup, RunStatus } from "../evaluation/RunSummary";
import { useCollectionParam } from "../hooks/useCollectionParam";
import { evalLink } from "../lib/evaluation";
import { formatDateTime } from "../lib/format";

function RunView({ collection, runId }: { collection: string; runId: string }) {
  const run = useEvalRun(collection, runId);
  const set = useEvalSet(collection, run.data?.set_id ?? "", run.isSuccess);
  const setName = set.data?.name;
  const crumbs = (
    <nav aria-label="Breadcrumb" className="breadcrumb">
      <Link to={evalLink("/evaluation", collection)}>Evaluation</Link>
      {run.data && (
        <>
          {" / "}
          <Link to={evalLink(`/evaluation/sets/${encodeURIComponent(run.data.set_id)}`, collection)}>
            {setName ?? "Set"}
          </Link>
        </>
      )}
    </nav>
  );
  if (run.isPending) {
    return (
      <>
        {crumbs}
        <Skeleton rows={6} />
      </>
    );
  }
  if (run.isError) {
    return (
      <>
        {crumbs}
        <ErrorNotice error={run.error} onRetry={() => void run.refetch()} />
      </>
    );
  }
  const data = run.data;
  return (
    <>
      {crumbs}
      <div className="page-header">
        <h1>Run of {setName ?? "the set"}</h1>
        <span className="page-summary">{formatDateTime(data.created_at)}</span>
      </div>
      <RunStatus collection={collection} run={data} />
      {data.aggregates && <RunMetrics run={data} aggregates={data.aggregates} />}
      <RunSetup run={data} />
      <ResultsSection collection={collection} run={data} items={set.data?.items ?? []} />
    </>
  );
}

export function EvalRunPage() {
  const { runId = "" } = useParams();
  const [collection] = useCollectionParam();
  if (!collection) {
    return <NeedCollection title="Evaluation run" />;
  }
  return <RunView collection={collection} runId={runId} />;
}
