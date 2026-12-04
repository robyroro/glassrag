import { useState } from "react";
import { Link, useNavigate, useParams } from "react-router";
import { useChunks, useDeleteDocument, useDocument } from "../api/queries";
import type { DocumentChunk } from "../api/types";
import { ErrorNotice } from "../components/ErrorNotice";
import { MetadataSection } from "../components/MetadataSection";
import { Skeleton } from "../components/Skeleton";
import { formatBytes, formatCount, formatDateTime, formatPages } from "../lib/format";

function ChunkItem({ chunk }: { chunk: DocumentChunk }) {
  const { ordinal, token_count, location } = chunk.metadata;
  const parts = [
    `#${ordinal}`,
    formatPages(location.page_start, location.page_end),
    location.heading_path.join(" › "),
    `chars ${location.char_start}–${location.char_end}`,
    `${token_count} tokens`,
  ].filter(Boolean);
  return (
    <li>
      <p className="chunk-meta mono">{parts.join(" · ")}</p>
      <p className="chunk-text">{chunk.text}</p>
    </li>
  );
}

export function DocumentPage() {
  const { name = "", id = "" } = useParams();
  const navigate = useNavigate();
  const document = useDocument(name, id);
  const chunks = useChunks(name, id);
  const remove = useDeleteDocument(name);
  const [confirming, setConfirming] = useState(false);
  const enc = encodeURIComponent(name);
  const back = `/collections/${enc}?collection=${enc}`;

  if (document.isPending) {
    return <Skeleton rows={6} />;
  }
  if (document.isError) {
    return <ErrorNotice error={document.error} onRetry={() => void document.refetch()} />;
  }
  const doc = document.data;
  const details: Array<[string, string]> = [
    ["Source", doc.source_uri ?? doc.source_key],
    ["Type", doc.mime_type],
    ["Version", String(doc.version)],
    ["Size", formatBytes(doc.size_bytes)],
    ["Chunks", formatCount(doc.chunk_count)],
    [
      "Access",
      doc.access_groups.length ? doc.access_groups.join(", ") : "All keys of the collection",
    ],
    ["Created", formatDateTime(doc.created_at)],
    ["Updated", formatDateTime(doc.updated_at)],
    ["Fingerprint", doc.fingerprint],
  ];

  return (
    <>
      <nav aria-label="Breadcrumb" className="breadcrumb">
        <Link to={`/collections?collection=${enc}`}>Collections</Link> /{" "}
        <Link to={back}>{name}</Link> / {doc.title}
      </nav>
      <div className="page-header">
        <h1>{doc.title}</h1>
        {!confirming && (
          <button type="button" onClick={() => setConfirming(true)}>
            Delete document
          </button>
        )}
      </div>
      {confirming && (
        <div className="confirm">
          <p>
            Delete this document and its {formatCount(doc.chunk_count)} chunks? This can't be
            undone.
          </p>
          <button
            type="button"
            className="danger"
            disabled={remove.isPending}
            onClick={() => remove.mutate(id, { onSuccess: () => void navigate(back) })}
          >
            Yes, delete document
          </button>
          <button type="button" onClick={() => setConfirming(false)}>
            Cancel
          </button>
        </div>
      )}
      {remove.isError && <ErrorNotice error={remove.error} />}
      <table className="details-table">
        <caption className="visually-hidden">Document details</caption>
        <tbody>
          {details.map(([label, value]) => (
            <tr key={label}>
              <th scope="row">{label}</th>
              <td className={label === "Fingerprint" ? "mono" : undefined}>{value}</td>
            </tr>
          ))}
        </tbody>
      </table>
      <MetadataSection collection={name} documentId={id} metadata={doc.metadata} />
      <section aria-labelledby="chunks-title">
        <h2 id="chunks-title">Chunks</h2>
        {chunks.isPending ? (
          <Skeleton rows={4} />
        ) : chunks.isError ? (
          <ErrorNotice error={chunks.error} onRetry={() => void chunks.refetch()} />
        ) : (
          <ol className="chunk-list" aria-label="Chunks">
            {chunks.data.items.map((chunk) => (
              <ChunkItem key={chunk.id} chunk={chunk} />
            ))}
          </ol>
        )}
      </section>
    </>
  );
}
