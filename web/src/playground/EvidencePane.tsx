import { formatPages } from "../lib/format";
import { findExcerpt } from "../lib/highlight";
import type { Evidence } from "./state";

const LOW_SUPPORT = 0.5;

function EvidenceBody({ evidence }: { evidence: Evidence }) {
  const { text, excerpt, location } = evidence;
  const span = excerpt ? findExcerpt(text, excerpt) : null;
  const pct = (offset: number) => (text.length ? (offset / text.length) * 100 : 0);
  const provenance = [
    formatPages(location.page_start, location.page_end),
    location.heading_path.join(" › "),
    `rank ${evidence.rank}`,
    `${evidence.score.toFixed(3)} ${evidence.scoreKind}`,
  ].filter(Boolean);

  return (
    <>
      <h3>
        {evidence.marker !== null ? `Evidence ${evidence.marker}` : `#${evidence.rank}`} · {evidence.title}
      </h3>
      <p className="chunk-meta mono">{provenance.join(" · ")}</p>
      {evidence.lexicalSupport !== null && (
        <p>
          Lexical support {evidence.lexicalSupport.toFixed(2)}
          {evidence.lexicalSupport < LOW_SUPPORT && (
            <span className="support-low"> Low: the passage may not support the statement.</span>
          )}
        </p>
      )}
      {evidence.entailment !== null && (
        <p>
          Entailment {evidence.entailment.toFixed(2)}
          {evidence.entailed === false && (
            <span className="support-low"> Not entailed: the passage may not state this.</span>
          )}
          {evidence.contradiction !== null &&
            evidence.contradiction >= 0.5 &&
            evidence.contradiction > evidence.entailment && (
              <span className="support-low"> The passage may contradict the statement.</span>
            )}
        </p>
      )}
      <div className="evidence-body">
        <div className="gutter" aria-hidden="true">
          {span && (
            <div
              className="gutter-mark"
              style={{ top: `${pct(span.start)}%`, height: `${Math.max(2, pct(span.end) - pct(span.start))}%` }}
            />
          )}
        </div>
        <p className="chunk-text">
          {span ? (
            <>
              {text.slice(0, span.start)}
              <mark>{text.slice(span.start, span.end)}</mark>
              {text.slice(span.end)}
            </>
          ) : (
            text
          )}
        </p>
      </div>
      {excerpt && !span && (
        <p className="hint">The cited excerpt wasn't found in this chunk's text, so nothing is highlighted.</p>
      )}
    </>
  );
}

export function EvidencePane({ evidence }: { evidence: Evidence | null }) {
  return (
    <section className="pane" aria-labelledby="evidence-title">
      <div className="pane-header">
        <h2 id="evidence-title">Evidence</h2>
      </div>
      {evidence ? (
        <EvidenceBody evidence={evidence} />
      ) : (
        <p className="hint">Select a citation or a retrieved chunk to see its text here.</p>
      )}
    </section>
  );
}
