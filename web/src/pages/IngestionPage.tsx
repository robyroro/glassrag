import { useState, type DragEvent, type FormEvent } from "react";
import { Link, useSearchParams } from "react-router";
import { useIngestionJob, useUpload } from "../api/queries";
import type { IngestionItemResult, IngestionJob } from "../api/types";
import { EmptyState } from "../components/EmptyState";
import { ErrorNotice } from "../components/ErrorNotice";
import { Skeleton } from "../components/Skeleton";
import { StatusBadge } from "../components/StatusBadge";
import { useCollectionParam } from "../hooks/useCollectionParam";
import { formatBytes, formatMs } from "../lib/format";
import { isFinal, isStalled } from "../lib/ingestion";

function ItemResult({ item }: { item: IngestionItemResult }) {
  switch (item.status) {
    case "indexed":
      return <StatusBadge tone="success">Indexed (v{item.version})</StatusBadge>;
    case "updated":
      return <StatusBadge tone="success">Updated to v{item.version}</StatusBadge>;
    case "unchanged":
      return <StatusBadge tone="neutral">Unchanged</StatusBadge>;
    case "duplicate":
      return (
        <StatusBadge tone="neutral">
          Duplicate of <span className="mono">{item.duplicate_of}</span>
        </StatusBadge>
      );
    case "failed":
      return (
        <>
          <StatusBadge tone="danger">Rejected</StatusBadge>{" "}
          <code className="mono">{item.error_code}</code> {item.error}
        </>
      );
  }
}

function statusText(job: IngestionJob): string {
  switch (job.status) {
    case "queued":
      return "Queued";
    case "running":
      return `Processing ${job.processed} of ${job.total} files`;
    case "completed":
      return `Finished: ${job.processed} of ${job.total} files`;
    case "failed":
      return `Failed after ${job.processed} of ${job.total} files`;
  }
}

function JobProgress({ id }: { id: string }) {
  const query = useIngestionJob(id);
  if (query.isPending) {
    return <Skeleton rows={3} />;
  }
  if (query.isError) {
    return <ErrorNotice error={query.error} onRetry={() => void query.refetch()} />;
  }
  const job = query.data;
  const enc = encodeURIComponent(job.collection);
  return (
    <section aria-labelledby="job-title">
      <h2 id="job-title">Upload to {job.collection}</h2>
      <p aria-live="polite">
        {statusText(job)}
        {isStalled(job) && (
          <>
            {" "}
            <StatusBadge tone="warning">Stalled (the server may have restarted)</StatusBadge>
          </>
        )}
      </p>
      <progress max={job.total || 1} value={job.processed} aria-label="Ingestion progress" />
      {job.items.length > 0 && (
        <table className="data-table">
          <caption className="visually-hidden">Upload results</caption>
          <thead>
            <tr>
              <th scope="col">File</th>
              <th scope="col">Result</th>
              <th scope="col" className="num">
                Chunks
              </th>
              <th scope="col" className="num">
                Time
              </th>
            </tr>
          </thead>
          <tbody>
            {job.items.map((item, i) => (
              <tr key={`${item.source}-${i}`}>
                <td>{item.source}</td>
                <td>
                  <ItemResult item={item} />
                </td>
                <td className="num">{item.chunk_count}</td>
                <td className="num">{formatMs(item.elapsed_ms)}</td>
              </tr>
            ))}
          </tbody>
        </table>
      )}
      {!isFinal(job.status) && job.total > job.processed && (
        <p className="hint">{job.total - job.processed} waiting</p>
      )}
      {isFinal(job.status) && (
        <p>
          <Link to={`/collections/${enc}?collection=${enc}`}>View documents</Link>
        </p>
      )}
    </section>
  );
}

export function IngestionPage() {
  const [collection] = useCollectionParam();
  const [params, setParams] = useSearchParams();
  const jobId = params.get("job");
  const upload = useUpload();
  const [files, setFiles] = useState<File[]>([]);
  const [dragging, setDragging] = useState(false);

  if (!collection) {
    return (
      <>
        <h1>Ingestion</h1>
        <EmptyState title="Choose a collection">
          Pick the collection to upload into from the selector at the top of the page.
        </EmptyState>
      </>
    );
  }

  function addFiles(list: FileList | null) {
    // Copy now: the browser empties dataTransfer.files after the drop event, and the input's
    // FileList is replaced when its value is reset below.
    const added = list ? Array.from(list) : [];
    if (added.length > 0) {
      setFiles((current) => [...current, ...added]);
    }
  }

  function onDrop(event: DragEvent) {
    event.preventDefault();
    setDragging(false);
    addFiles(event.dataTransfer.files);
  }

  function submit(event: FormEvent) {
    event.preventDefault();
    if (files.length === 0 || !collection) {
      return;
    }
    upload.mutate(
      { collection, files },
      {
        onSuccess: (job) => {
          setFiles([]);
          setParams((current) => {
            const next = new URLSearchParams(current);
            next.set("job", job.id);
            return next;
          });
        },
      },
    );
  }

  return (
    <>
      <div className="page-header">
        <h1>Ingestion</h1>
        <span className="page-summary">
          into <span className="mono">{collection}</span>
        </span>
      </div>
      <form onSubmit={submit}>
        <div
          className={`drop-zone${dragging ? " dragging" : ""}`}
          onDragOver={(event) => {
            event.preventDefault();
            setDragging(true);
          }}
          onDragLeave={() => setDragging(false)}
          onDrop={onDrop}
        >
          <label htmlFor="files">Choose files</label>
          <input
            id="files"
            type="file"
            multiple
            onChange={(event) => {
              addFiles(event.target.files);
              event.target.value = "";
            }}
          />
          <span>or drop them here.</span>
          <p className="hint">
            PDF, DOCX, Markdown, HTML, plain text, CSV, JSON and JSON Lines. The server limits
            each upload, by default to 32 files and 50 MB per file. Uploading a file with the same
            name again creates a new version.
          </p>
        </div>
        {files.length > 0 && (
          <>
            <ul className="file-list" aria-label="Selected files">
              {files.map((file, i) => (
                <li key={`${file.name}-${i}`}>
                  <span>{file.name}</span>
                  <span className="mono">{formatBytes(file.size)}</span>
                  <button
                    type="button"
                    className="ghost"
                    aria-label={`Remove ${file.name}`}
                    onClick={() => setFiles((current) => current.filter((_, j) => j !== i))}
                  >
                    Remove
                  </button>
                </li>
              ))}
            </ul>
            <button type="submit" className="primary" disabled={upload.isPending}>
              Upload {files.length} {files.length === 1 ? "file" : "files"}
            </button>
          </>
        )}
      </form>
      {upload.isError && <ErrorNotice error={upload.error} />}
      {jobId && <JobProgress id={jobId} />}
    </>
  );
}
