import type { ComparedQuestion, ErroredQuestion, EvalComparison, EvalError } from "../api/types";
import {
  compareMetricNames,
  direction,
  DIRECTION_TEXT,
  fieldLabel,
  formatDelta,
  formatField,
  formatScore,
  isLatencyMetric,
  metricLabel,
  plural,
} from "../lib/evaluation";
import { formatMs } from "../lib/format";

function notes(c: EvalComparison): string[] {
  const list: string[] = [];
  if (c.partial.base) {
    list.push("The base run stopped early; its aggregates cover only part of the set.");
  }
  if (c.partial.candidate) {
    list.push("The candidate run stopped early; its aggregates cover only part of the set.");
  }
  if (c.skipped > 0) {
    const one = c.skipped === 1;
    list.push(
      `${plural(c.skipped, "question")} ${one ? "was" : "were"} not compared because a run stopped before reaching ${one ? "it" : "them"}.`,
    );
  }
  if (c.unscored > 0) {
    list.push(
      `${plural(c.unscored, "question")} ${c.unscored === 1 ? "has" : "have"} no ${metricLabel(c.metric)} in one of the runs.`,
    );
  }
  return list;
}

function MetricChanges({ c }: { c: EvalComparison }) {
  return (
    <section aria-labelledby="metric-changes-title">
      <h2 id="metric-changes-title">Metrics</h2>
      {c.metrics.length === 0 ? (
        <p className="muted">The runs have no aggregate metric in common.</p>
      ) : (
        <table className="data-table">
          <caption className="visually-hidden">Metric changes</caption>
          <thead>
            <tr>
              <th scope="col">Metric</th>
              <th scope="col" className="num">
                Base
              </th>
              <th scope="col" className="num">
                Candidate
              </th>
              <th scope="col">Change</th>
            </tr>
          </thead>
          <tbody>
            {[...c.metrics]
              .sort((a, b) => compareMetricNames(a.name, b.name))
              .map((m) => {
              const latency = isLatencyMetric(m.name);
              const dir = direction(m.difference, m.higher_is_better, latency);
              const show = (value: number) => (latency ? formatMs(value) : formatScore(value));
              return (
                <tr key={m.name}>
                  <th scope="row">{metricLabel(m.name)}</th>
                  <td className="num mono">{show(m.base)}</td>
                  <td className="num mono">{show(m.candidate)}</td>
                  <td>
                    <span className={`mono delta-${dir}`}>
                      {formatDelta(m.difference, latency)} {DIRECTION_TEXT[dir]}
                    </span>
                  </td>
                </tr>
              );
            })}
          </tbody>
        </table>
      )}
    </section>
  );
}

function FieldChanges({ c }: { c: EvalComparison }) {
  const rows = [
    ...c.snapshot_changes.map((change) => ({ kind: "Snapshot", change })),
    ...c.parameter_changes.map((change) => ({ kind: "Parameter", change })),
  ];
  return (
    <section aria-labelledby="field-changes-title">
      <h2 id="field-changes-title">What changed</h2>
      {rows.length === 0 ? (
        <p className="muted">Same collection revision, models and parameters.</p>
      ) : (
        <table className="data-table">
          <caption className="visually-hidden">Snapshot and parameter changes</caption>
          <thead>
            <tr>
              <th scope="col">Kind</th>
              <th scope="col">Field</th>
              <th scope="col">Base</th>
              <th scope="col">Candidate</th>
            </tr>
          </thead>
          <tbody>
            {rows.map(({ kind, change }) => (
              <tr key={`${kind}-${change.field}`}>
                <td>{kind}</td>
                <th scope="row">{fieldLabel(change.field)}</th>
                <td className="mono">{formatField(change.base)}</td>
                <td className="mono">{formatField(change.candidate)}</td>
              </tr>
            ))}
          </tbody>
        </table>
      )}
    </section>
  );
}

function QuestionTable({ title, rows }: { title: string; rows: ComparedQuestion[] }) {
  if (rows.length === 0) {
    return <p className="muted">None.</p>;
  }
  return (
    <table className="data-table">
      <caption className="visually-hidden">{title} questions</caption>
      <thead>
        <tr>
          <th scope="col">Question</th>
          <th scope="col" className="num">
            Base
          </th>
          <th scope="col" className="num">
            Candidate
          </th>
          <th scope="col" className="num">
            Change
          </th>
        </tr>
      </thead>
      <tbody>
        {rows.map((row) => (
          <tr key={row.position}>
            <td>{row.question}</td>
            <td className="num mono">{formatScore(row.base)}</td>
            <td className="num mono">{formatScore(row.candidate)}</td>
            <td className="num mono">{formatDelta(row.difference)}</td>
          </tr>
        ))}
      </tbody>
    </table>
  );
}

function errorText(error: EvalError | null): string {
  return error ? `${error.code}: ${error.message}` : "ok";
}

function ErrorTable({ rows }: { rows: ErroredQuestion[] }) {
  return (
    <>
      <h3>Failed in either run ({rows.length})</h3>
      {rows.length === 0 ? (
        <p className="muted">None.</p>
      ) : (
        <table className="data-table">
          <caption className="visually-hidden">Questions that failed</caption>
          <thead>
            <tr>
              <th scope="col">Question</th>
              <th scope="col">Base</th>
              <th scope="col">Candidate</th>
            </tr>
          </thead>
          <tbody>
            {rows.map((row) => (
              <tr key={row.position}>
                <td>{row.question}</td>
                <td>{errorText(row.base_error)}</td>
                <td>{errorText(row.candidate_error)}</td>
              </tr>
            ))}
          </tbody>
        </table>
      )}
    </>
  );
}

export function CompareSections({ comparison: c }: { comparison: EvalComparison }) {
  const q = c.questions;
  const list = notes(c);
  return (
    <>
      {list.length > 0 && (
        <div className="notice notice-warning">
          {list.map((note) => (
            <p key={note} className="notice-meta">
              {note}
            </p>
          ))}
        </div>
      )}
      <MetricChanges c={c} />
      <FieldChanges c={c} />
      <section aria-labelledby="question-changes-title">
        <h2 id="question-changes-title">Questions by {metricLabel(c.metric)}</h2>
        <h3>Regressed ({q.regressed.length})</h3>
        <QuestionTable title="Regressed" rows={q.regressed} />
        <h3>Improved ({q.improved.length})</h3>
        <QuestionTable title="Improved" rows={q.improved} />
        <details className="collapsible">
          <summary>Unchanged ({q.unchanged.length})</summary>
          <QuestionTable title="Unchanged" rows={q.unchanged} />
        </details>
        <ErrorTable rows={q.errors} />
      </section>
    </>
  );
}
