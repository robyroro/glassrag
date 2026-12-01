import { Link, useParams, useSearchParams } from "react-router";
import { DOCUMENTS_PAGE_SIZE, useCollection, useDocuments } from "../api/queries";
import { EmptyState } from "../components/EmptyState";
import { ErrorNotice } from "../components/ErrorNotice";
import { Skeleton } from "../components/Skeleton";
import { formatBytes, formatCount, formatDateTime } from "../lib/format";

export function CollectionPage() {
  const { name = "" } = useParams();
  const [params, setParams] = useSearchParams();
  const offset = Math.max(0, Number(params.get("offset") ?? "0") || 0);
  const collection = useCollection(name);
  const documents = useDocuments(name, offset);
  const enc = encodeURIComponent(name);
  const query = `?collection=${enc}`;

  function goTo(nextOffset: number) {
    setParams((current) => {
      const next = new URLSearchParams(current);
      if (nextOffset > 0) {
        next.set("offset", String(nextOffset));
      } else {
        next.delete("offset");
      }
      return next;
    });
  }

  if (collection.isError) {
    return (
      <>
        <nav aria-label="Breadcrumb" className="breadcrumb">
          <Link to="/collections">Collections</Link>
        </nav>
        <ErrorNotice error={collection.error} onRetry={() => void collection.refetch()} />
      </>
    );
  }

  let body;
  if (documents.isPending) {
    body = <Skeleton rows={6} />;
  } else if (documents.isError) {
    body = <ErrorNotice error={documents.error} onRetry={() => void documents.refetch()} />;
  } else if (documents.data.items.length === 0 && offset === 0) {
    body = (
      <EmptyState
        title={`Upload documents to ${name}`}
        action={<Link to={`/ingestion${query}`}>Go to ingestion</Link>}
      >
        Documents you upload are parsed, chunked and indexed into this collection.
      </EmptyState>
    );
  } else {
    const items = documents.data.items;
    body = (
      <>
        <table className="data-table">
          <caption className="visually-hidden">Documents in {name}</caption>
          <thead>
            <tr>
              <th scope="col">Title</th>
              <th scope="col">Type</th>
              <th scope="col" className="num">
                Version
              </th>
              <th scope="col" className="num">
                Chunks
              </th>
              <th scope="col" className="num">
                Size
              </th>
              <th scope="col">Updated</th>
            </tr>
          </thead>
          <tbody>
            {items.map((d) => (
              <tr key={d.id}>
                <td>
                  <Link to={`/collections/${enc}/documents/${encodeURIComponent(d.id)}${query}`}>
                    {d.title}
                  </Link>
                </td>
                <td className="mono">{d.mime_type}</td>
                <td className="num">{d.version}</td>
                <td className="num">{formatCount(d.chunk_count)}</td>
                <td className="num">{formatBytes(d.size_bytes)}</td>
                <td>{formatDateTime(d.updated_at)}</td>
              </tr>
            ))}
          </tbody>
        </table>
        <div className="pager">
          <span>
            Showing {offset + 1}–{offset + items.length}
          </span>
          <button
            type="button"
            aria-label="Previous page"
            disabled={offset === 0}
            onClick={() => goTo(Math.max(0, offset - DOCUMENTS_PAGE_SIZE))}
          >
            Previous
          </button>
          <button
            type="button"
            aria-label="Next page"
            disabled={documents.data.next_offset === null}
            onClick={() => goTo(documents.data.next_offset ?? offset)}
          >
            Next
          </button>
        </div>
      </>
    );
  }

  const info = collection.data;
  return (
    <>
      <nav aria-label="Breadcrumb" className="breadcrumb">
        <Link to={`/collections${query}`}>Collections</Link> / {name}
      </nav>
      <div className="page-header">
        <h1>{name}</h1>
        {info && (
          <span className="page-summary">
            {formatCount(info.document_count)} documents · {formatCount(info.chunk_count)} chunks
            · <span className="mono">{info.embedding_model}</span>
          </span>
        )}
      </div>
      {body}
    </>
  );
}
