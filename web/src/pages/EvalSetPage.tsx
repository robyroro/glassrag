import { Link, useParams } from "react-router";
import { useEvalSet } from "../api/evaluation";
import { ErrorNotice } from "../components/ErrorNotice";
import { Skeleton } from "../components/Skeleton";
import "../evaluation/evaluation.css";
import { NeedCollection } from "../evaluation/NeedCollection";
import { QuestionsSection } from "../evaluation/QuestionsSection";
import { RunForm } from "../evaluation/RunForm";
import { RunsTable } from "../evaluation/RunsTable";
import { useCollectionParam } from "../hooks/useCollectionParam";
import { evalLink, plural } from "../lib/evaluation";

function SetView({ collection, setId }: { collection: string; setId: string }) {
  const set = useEvalSet(collection, setId);
  const crumbs = (
    <nav aria-label="Breadcrumb" className="breadcrumb">
      <Link to={evalLink("/evaluation", collection)}>Evaluation</Link>
      {set.data && <> / {set.data.name}</>}
    </nav>
  );
  if (set.isPending) {
    return (
      <>
        {crumbs}
        <Skeleton rows={4} />
      </>
    );
  }
  if (set.isError) {
    return (
      <>
        {crumbs}
        <ErrorNotice error={set.error} onRetry={() => void set.refetch()} />
      </>
    );
  }
  const data = set.data;
  return (
    <>
      {crumbs}
      <div className="page-header">
        <h1>{data.name}</h1>
        <span className="page-summary">
          {plural(data.item_count, "question")} in <span className="mono">{collection}</span>
        </span>
      </div>
      {data.description && <p>{data.description}</p>}
      <RunForm collection={collection} setId={setId} />
      <RunsTable collection={collection} setId={setId} />
      <QuestionsSection items={data.items} />
    </>
  );
}

export function EvalSetPage() {
  const { setId = "" } = useParams();
  const [collection] = useCollectionParam();
  if (!collection) {
    return <NeedCollection title="Evaluation set" />;
  }
  return <SetView collection={collection} setId={setId} />;
}
