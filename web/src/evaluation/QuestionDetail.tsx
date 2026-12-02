import { Link } from "react-router";
import type { AnswerStatus, EvalAnswerRecord, EvalItem, EvalResult, EvalRun } from "../api/types";
import { StatusBadge, type Tone } from "../components/StatusBadge";
import { isErrorResult, playgroundParamsFor } from "../lib/evaluation";
import { playgroundSearch } from "../lib/playgroundParams";

const ANSWER_STATUS: Record<AnswerStatus, [Tone, string]> = {
  answered: ["success", "Answered"],
  unsupported: ["warning", "Unsupported"],
  abstained: ["neutral", "Abstained"],
};

export function AnswerBadge({ status }: { status: AnswerStatus }) {
  const [tone, label] = ANSWER_STATUS[status];
  return <StatusBadge tone={tone}>{label}</StatusBadge>;
}

function AnswerDetail({ answer, item }: { answer: EvalAnswerRecord; item: EvalItem | undefined }) {
  return (
    <>
      <h3>Answer</h3>
      <p>
        <AnswerBadge status={answer.status} />
      </p>
      <p className="answer-text">{answer.text}</p>
      {answer.citations.length > 0 && (
        <ul aria-label="Citations">
          {answer.citations.map((c) => (
            <li key={c.marker}>
              [{c.marker}] <span className="mono">{c.source_key ?? "a deleted document"}</span>
              {c.lexical_support !== null && <> · support {c.lexical_support.toFixed(2)}</>}
            </li>
          ))}
        </ul>
      )}
      {item && item.answers.length > 0 && (
        <p className="muted">Reference answers: {item.answers.join(" | ")}</p>
      )}
    </>
  );
}

export function QuestionDetail({
  result,
  item,
  run,
  collection,
}: {
  result: EvalResult;
  item: EvalItem | undefined;
  run: EvalRun;
  collection: string;
}) {
  const link = item
    ? `/playground${playgroundSearch(playgroundParamsFor(item.question, collection, run.params))}`
    : null;
  const playground = link && (
    <p>
      <Link to={link}>Open in Playground</Link>
    </p>
  );
  if (isErrorResult(result)) {
    return (
      <div className="result-detail">
        <p>
          The question failed with <code className="mono">{result.error.code}</code>: {result.error.message}
        </p>
        {playground}
      </div>
    );
  }
  const relevant = item?.relevant ?? {};
  return (
    <div className="result-detail">
      {item && !item.answerable && (
        <p className="muted">This question is marked unanswerable: the right outcome is an abstention.</p>
      )}
      <h3>Ranked documents</h3>
      {result.ranked_documents.length === 0 ? (
        <p className="muted">No documents came back.</p>
      ) : (
        <ol className="ranked-list" aria-label="Ranked documents">
          {result.ranked_documents.map((doc) => {
            const grade = relevant[doc.source_key];
            return (
              <li key={doc.document_id}>
                {doc.title} <span className="mono">{doc.source_key}</span>{" "}
                <span className="mono muted">
                  {doc.score.toFixed(3)} {doc.score_kind}
                </span>
                {grade !== undefined && (
                  <>
                    {" "}
                    <StatusBadge tone="success">{grade === 1 ? "Relevant" : `Relevant, grade ${grade}`}</StatusBadge>
                  </>
                )}
              </li>
            );
          })}
        </ol>
      )}
      {result.missing_documents.length > 0 && (
        <p className="notice notice-warning">
          Missing from the collection, still counted as relevant: {result.missing_documents.join(", ")}
        </p>
      )}
      {result.answer && <AnswerDetail answer={result.answer} item={item} />}
      {playground}
    </div>
  );
}
