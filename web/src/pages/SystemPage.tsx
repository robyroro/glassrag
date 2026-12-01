import { useMetrics, useModels, useReadiness } from "../api/queries";
import type { MetricsSnapshot } from "../api/types";
import { ErrorNotice } from "../components/ErrorNotice";
import { Skeleton } from "../components/Skeleton";
import { StatusBadge } from "../components/StatusBadge";
import { formatCount, formatMs } from "../lib/format";

const CHECK_LABELS: Record<string, string> = {
  metadata_store: "Metadata store",
  vector_store: "Vector store",
};

function sum(responses: Record<string, number>, test: (status: number) => boolean): number {
  return Object.entries(responses).reduce(
    (total, [status, count]) => (test(Number(status)) ? total + count : total),
    0,
  );
}

function routeRows(snapshot: MetricsSnapshot) {
  return Object.entries(snapshot.routes)
    .map(([route, m]) => ({
      route,
      requests: sum(m.responses, () => true),
      clientErrors: sum(m.responses, (s) => s >= 400 && s < 500),
      serverErrors: sum(m.responses, (s) => s >= 500),
      p50: m.latency_ms.p50,
      p95: m.latency_ms.p95,
    }))
    .sort((a, b) => b.requests - a.requests || a.route.localeCompare(b.route));
}

export function SystemPage() {
  const models = useModels();
  const readiness = useReadiness();
  const metrics = useMetrics();

  return (
    <>
      <div className="page-header">
        <h1>System</h1>
        <button
          type="button"
          onClick={() => {
            void models.refetch();
            void readiness.refetch();
            void metrics.refetch();
          }}
        >
          Refresh
        </button>
      </div>

      <section aria-labelledby="models-title">
        <h2 id="models-title">Models</h2>
        {models.isPending ? (
          <Skeleton rows={3} />
        ) : models.isError ? (
          <ErrorNotice error={models.error} onRetry={() => void models.refetch()} />
        ) : (
          <dl className="meta-list">
            <dt>Embedding</dt>
            <dd>
              <span className="mono">
                {models.data.embedding.provider}:{models.data.embedding.model}
              </span>{" "}
              · {models.data.embedding.dimension} dimensions
            </dd>
            <dt>Reranker</dt>
            <dd>
              {models.data.reranker ? (
                <span className="mono">{models.data.reranker.model}</span>
              ) : (
                "None configured"
              )}
            </dd>
            <dt>Generation</dt>
            <dd>
              {models.data.generation ? (
                <>
                  <span className="mono">
                    {models.data.generation.provider}:{models.data.generation.model}
                  </span>
                  {models.data.generation.remote && (
                    <>
                      {" "}
                      <StatusBadge tone="warning">Remote</StatusBadge>
                    </>
                  )}
                </>
              ) : (
                "None configured. Answer queries are unavailable."
              )}
            </dd>
          </dl>
        )}
      </section>

      <section aria-labelledby="readiness-title">
        <h2 id="readiness-title">Readiness</h2>
        {readiness.isPending ? (
          <Skeleton rows={2} />
        ) : readiness.isError ? (
          <ErrorNotice error={readiness.error} onRetry={() => void readiness.refetch()} />
        ) : (
          <>
            <p>
              {readiness.data.status === "ready" ? (
                <StatusBadge tone="success">Ready</StatusBadge>
              ) : (
                <StatusBadge tone="danger">Unavailable</StatusBadge>
              )}
            </p>
            <ul className="file-list">
              {Object.entries(readiness.data.checks).map(([check, ok]) => {
                const label = CHECK_LABELS[check] ?? check;
                return (
                  <li key={check} aria-label={`${label}: ${ok ? "OK" : "Failing"}`}>
                    <span>{label}</span>
                    <StatusBadge tone={ok ? "success" : "danger"}>
                      {ok ? "OK" : "Failing"}
                    </StatusBadge>
                  </li>
                );
              })}
            </ul>
          </>
        )}
      </section>

      <section aria-labelledby="requests-title">
        <h2 id="requests-title">Requests</h2>
        {metrics.isPending ? (
          <Skeleton rows={4} />
        ) : metrics.isError ? (
          <ErrorNotice error={metrics.error} onRetry={() => void metrics.refetch()} />
        ) : Object.keys(metrics.data.routes).length === 0 ? (
          <p className="hint">No requests recorded since the server started.</p>
        ) : (
          <>
            <p className="hint">
              Counts since the server started; latency over each route's most recent requests.
            </p>
            <table className="data-table">
              <caption className="visually-hidden">Requests per route</caption>
              <thead>
                <tr>
                  <th scope="col">Route</th>
                  <th scope="col" className="num">
                    Requests
                  </th>
                  <th scope="col" className="num">
                    4xx
                  </th>
                  <th scope="col" className="num">
                    5xx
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
                {routeRows(metrics.data).map((row) => (
                  <tr key={row.route}>
                    <td className="mono">{row.route}</td>
                    <td className="num">{formatCount(row.requests)}</td>
                    <td className="num">{formatCount(row.clientErrors)}</td>
                    <td className="num">{formatCount(row.serverErrors)}</td>
                    <td className="num">{row.p50 === undefined ? "" : formatMs(row.p50)}</td>
                    <td className="num">{row.p95 === undefined ? "" : formatMs(row.p95)}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </>
        )}
      </section>
    </>
  );
}
