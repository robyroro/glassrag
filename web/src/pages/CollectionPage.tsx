import { useEffect, useState } from "react";
import { Link, useParams, useSearchParams } from "react-router";
import { DOCUMENTS_PAGE_SIZE, useCollection, useDocuments } from "../api/queries";
import {
  type BulkOutcome,
  DocumentBulkActions,
  describeOutcome,
} from "../components/DocumentBulkActions";
import { EmptyState } from "../components/EmptyState";
import { ErrorNotice } from "../components/ErrorNotice";
import { Skeleton } from "../components/Skeleton";
import { formatBytes, formatCount, formatDateTime } from "../lib/format";

export function CollectionPage() {
  const { name = "" } = useParams();
  const [params, setParams] = useSearchParams();
  const offset = Math.max(0, Number(params.get("offset") ?? "0") || 0);
  const q = params.get("q") ?? "";
  const collection = useCollection(name);
  const documents = useDocuments(name, offset, q);
  const enc = encodeURIComponent(name);
  const query = `?collection=${enc}`;
  // The search text belongs to one collection; another collection starts from its URL.
  const [searchState, setSearchState] = useState({ name, text: q });
  const search = searchState.name === name ? searchState.text : q;
  // Selection and the last bulk outcome belong to one page of one listing.
  const scope = `${name}|${offset}|${q}`;
  const [selection, setSelection] = useState<{ scope: string; ids: string[] }>({
    scope,
    ids: [],
  });
  const [outcome, setOutcome] = useState<{ scope: string; value: BulkOutcome } | null>(null);
  const selected = selection.scope === scope ? selection.ids : [];

  useEffect(() => {
    const trimmed = search.trim();
    if (trimmed === q) {
      return;
    }
    const timer = setTimeout(() => {
      setParams((current) => {
        const next = new URLSearchParams(current);
        next.delete("offset");
        if (trimmed) {
          next.set("q", trimmed);
        } else {
          next.delete("q");
        }
        return next;
      });
    }, 300);
    return () => clearTimeout(timer);
  }, [search, q, setParams]);

  function toggle(id: string, on: boolean) {
    setSelection({
      scope,
      ids: on ? [...selected.filter((s) => s !== id), id] : selected.filter((s) => s !== id),
    });
  }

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
  } else if (documents.data.items.length === 0 && offset === 0 && q) {
    body = <p className="hint">No documents match “{q}”.</p>;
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
    const allSelected = items.length > 0 && items.every((d) => selected.includes(d.id));
    body = (
      <>
        {selected.length > 0 && (
          <DocumentBulkActions
            key={scope}
            collection={name}
            selected={selected}
            onClear={() => setSelection({ scope, ids: [] })}
            onDone={(value) => {
              setOutcome({ scope, value });
              setSelection({ scope, ids: [] });
            }}
          />
        )}
        <table className="data-table">
          <caption className="visually-hidden">Documents in {name}</caption>
          <thead>
            <tr>
              <th scope="col" className="select-cell">
                <input
                  type="checkbox"
                  aria-label="Select all documents on this page"
                  checked={allSelected}
                  onChange={(event) =>
                    setSelection({
                      scope,
                      ids: event.target.checked ? items.map((d) => d.id) : [],
                    })
                  }
                />
              </th>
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
                <td className="select-cell">
                  <input
                    type="checkbox"
                    aria-label={`Select ${d.title}`}
                    checked={selected.includes(d.id)}
                    onChange={(event) => toggle(d.id, event.target.checked)}
                  />
                </td>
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
      <div className="search-field">
        <label htmlFor="document-search">Search documents</label>
        <input
          id="document-search"
          type="search"
          value={search}
          placeholder="Title or source"
          onChange={(event) => setSearchState({ name, text: event.target.value })}
        />
      </div>
      {outcome && outcome.scope === scope && (
        <p role="status" className="notice">
          {describeOutcome(outcome.value)}
        </p>
      )}
      {body}
    </>
  );
}
