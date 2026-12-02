import { useId, useState } from "react";
import { RESULTS_PAGE_SIZE, useEvalResults } from "../api/evaluation";
import type { EvalItem, EvalResult, EvalRun } from "../api/types";
import { ErrorNotice } from "../components/ErrorNotice";
import { Skeleton } from "../components/Skeleton";
import { StatusBadge } from "../components/StatusBadge";
import { formatScore, isActive, isErrorResult, maxK, metricLabel } from "../lib/evaluation";
import { formatMs } from "../lib/format";
import { AnswerBadge, QuestionDetail } from "./QuestionDetail";

function ResultRow({
  result,
  item,
  run,
  collection,
  columns,
}: {
  result: EvalResult;
  item: EvalItem | undefined;
  run: EvalRun;
  collection: string;
  columns: number;
}) {
  const [open, setOpen] = useState(false);
  const detailId = useId();
  const question = item?.question ?? result.item_id;
  const k = maxK(run.params);
  return (
    <>
      <tr>
        <td>{question}</td>
        {isErrorResult(result) ? (
          <td colSpan={columns - 2}>
            <StatusBadge tone="danger">Failed</StatusBadge> <code className="mono">{result.error.code}</code>{" "}
            {result.error.message}
          </td>
        ) : (
          <>
            <td className="num mono">{formatScore(result.metrics?.[`ndcg@${k}`])}</td>
            <td className="num mono">{formatScore(result.metrics?.[`recall@${k}`])}</td>
            <td className="num">{result.first_relevant_rank ?? "–"}</td>
            {run.params.answers && (
              <>
                <td>{result.answer ? <AnswerBadge status={result.answer.status} /> : "–"}</td>
                <td className="num mono">{formatScore(result.answer?.contains_answer)}</td>
              </>
            )}
            <td className="num">{formatMs(result.retrieval_latency_ms)}</td>
          </>
        )}
        <td>
          <button
            type="button"
            className="ghost"
            aria-label={`Details for ${question}`}
            aria-expanded={open}
            aria-controls={open ? detailId : undefined}
            onClick={() => setOpen((value) => !value)}
          >
            Details
          </button>
        </td>
      </tr>
      {open && (
        <tr id={detailId}>
          <td colSpan={columns}>
            <QuestionDetail result={result} item={item} run={run} collection={collection} />
          </td>
        </tr>
      )}
    </>
  );
}

export function ResultsSection({
  collection,
  run,
  items,
}: {
  collection: string;
  run: EvalRun;
  items: EvalItem[];
}) {
  const [errorsOnly, setErrorsOnly] = useState(false);
  const [offset, setOffset] = useState(0);
  const k = maxK(run.params);
  const ended = !isActive(run.status);
  const sort = (run.aggregates?.judged ?? 0) > 0 ? `ndcg@${k}` : "position";
  const results = useEvalResults(collection, run.id, {
    sort,
    errorsOnly,
    offset,
    enabled: ended && run.processed > 0,
  });
  const answers = run.params.answers;
  const columns = answers ? 8 : 6;

  let body;
  if (!ended) {
    body = <p className="muted">Per-question results appear when the run ends.</p>;
  } else if (run.processed === 0) {
    body = <p className="muted">The run ended before any question was processed.</p>;
  } else if (results.isPending) {
    body = <Skeleton rows={5} />;
  } else if (results.isError) {
    body = <ErrorNotice error={results.error} onRetry={() => void results.refetch()} />;
  } else {
    const page = results.data;
    body = (
      <>
        <table className="data-table">
          <caption className="visually-hidden">Per-question results</caption>
          <thead>
            <tr>
              <th scope="col">Question</th>
              <th scope="col" className="num">
                {metricLabel(`ndcg@${k}`)}
              </th>
              <th scope="col" className="num">
                {metricLabel(`recall@${k}`)}
              </th>
              <th scope="col" className="num">
                First relevant
              </th>
              {answers && (
                <>
                  <th scope="col">Answer</th>
                  <th scope="col" className="num">
                    Contains answer
                  </th>
                </>
              )}
              <th scope="col" className="num">
                Latency
              </th>
              <th scope="col">
                <span className="visually-hidden">Details</span>
              </th>
            </tr>
          </thead>
          <tbody>
            {page.items.map((result) => (
              <ResultRow
                key={result.position}
                result={result}
                item={items[result.position]}
                run={run}
                collection={collection}
                columns={columns}
              />
            ))}
          </tbody>
        </table>
        {(page.next_offset !== null || offset > 0) && (
          <div className="pager">
            <span>
              Showing {offset + 1}–{offset + page.items.length} of {page.total}
            </span>
            <button
              type="button"
              aria-label="Previous page"
              disabled={offset === 0}
              onClick={() => setOffset(Math.max(0, offset - RESULTS_PAGE_SIZE))}
            >
              Previous
            </button>
            <button
              type="button"
              aria-label="Next page"
              disabled={page.next_offset === null}
              onClick={() => setOffset(page.next_offset ?? offset)}
            >
              Next
            </button>
          </div>
        )}
      </>
    );
  }

  return (
    <section aria-labelledby="results-title">
      <h2 id="results-title">Questions</h2>
      {ended && run.processed > 0 && (
        <div className="table-actions">
          <span className="muted">
            {sort === "position"
              ? "In set order."
              : `Weakest first by ${metricLabel(sort)}; failed questions last.`}
          </span>
          <label className="check-row">
            <input
              type="checkbox"
              checked={errorsOnly}
              disabled={run.errors === 0}
              onChange={(event) => {
                setErrorsOnly(event.target.checked);
                setOffset(0);
              }}
            />
            Only failed questions ({run.errors})
          </label>
        </div>
      )}
      {body}
    </section>
  );
}
