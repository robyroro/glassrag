import { Fragment, useState, type FormEvent } from "react";
import { Link } from "react-router";
import { ApiError } from "../api/errors";
import { useCollections, useCreateCollection, useDeleteCollection } from "../api/queries";
import { ConfirmByName } from "../components/ConfirmByName";
import { EmptyState } from "../components/EmptyState";
import { ErrorNotice } from "../components/ErrorNotice";
import { Skeleton } from "../components/Skeleton";
import { useCollectionParam } from "../hooks/useCollectionParam";
import { formatCount, formatDateTime } from "../lib/format";

const NAME = /^[a-z0-9][a-z0-9_-]{0,62}$/;
const NAME_RULE =
  "Use 1–63 lowercase letters, digits, '_' or '-', starting with a letter or digit.";

function collectionLink(name: string): string {
  const enc = encodeURIComponent(name);
  return `/collections/${enc}?collection=${enc}`;
}

function CreateCollectionForm() {
  const create = useCreateCollection();
  const [, setCollection] = useCollectionParam();
  const [name, setName] = useState("");
  const [localError, setLocalError] = useState<string | null>(null);
  const serverError = create.error instanceof ApiError ? create.error.message : null;
  const error = localError ?? serverError;

  function submit(event: FormEvent) {
    event.preventDefault();
    const value = name.trim();
    if (!value) {
      setLocalError("Enter a collection name.");
      return;
    }
    if (!NAME.test(value)) {
      setLocalError(NAME_RULE);
      return;
    }
    create.mutate(value, {
      onSuccess: (info) => {
        setName("");
        setCollection(info.name);
      },
    });
  }

  return (
    <form className="inline-form" onSubmit={submit}>
      <label htmlFor="new-collection">New collection</label>
      <input
        id="new-collection"
        value={name}
        placeholder="handbook"
        autoComplete="off"
        spellCheck={false}
        aria-invalid={error ? true : undefined}
        aria-describedby={error ? "new-collection-error" : "new-collection-hint"}
        onChange={(event) => {
          setName(event.target.value);
          setLocalError(null);
          create.reset();
        }}
      />
      <button type="submit" className="primary" disabled={create.isPending}>
        Create collection
      </button>
      {error ? (
        <span id="new-collection-error" role="alert" className="field-error">
          {error}
        </span>
      ) : (
        <span id="new-collection-hint" className="hint">
          Uses the server's current embedding model. {NAME_RULE}
        </span>
      )}
    </form>
  );
}

export function CollectionsPage() {
  const collections = useCollections();
  const remove = useDeleteCollection();
  const [active, setActive] = useCollectionParam();
  const [deleting, setDeleting] = useState<string | null>(null);

  function confirmDelete(name: string) {
    remove.mutate(name, {
      onSuccess: () => {
        setDeleting(null);
        if (active === name) {
          setActive(null);
        }
      },
    });
  }

  let body;
  if (collections.isPending) {
    body = <Skeleton rows={4} />;
  } else if (collections.isError) {
    body = (
      <ErrorNotice error={collections.error} onRetry={() => void collections.refetch()} />
    );
  } else if (collections.data.items.length === 0) {
    body = (
      <EmptyState title="Create your first collection">
        A collection holds documents indexed with one embedding model. Name it above, then upload
        documents on the Ingestion page.
      </EmptyState>
    );
  } else {
    body = (
      <table className="data-table">
        <caption className="visually-hidden">Collections</caption>
        <thead>
          <tr>
            <th scope="col">Name</th>
            <th scope="col">Embedding model</th>
            <th scope="col" className="num">
              Dimension
            </th>
            <th scope="col" className="num">
              Documents
            </th>
            <th scope="col" className="num">
              Chunks
            </th>
            <th scope="col">Created</th>
            <th scope="col">
              <span className="visually-hidden">Actions</span>
            </th>
          </tr>
        </thead>
        <tbody>
          {collections.data.items.map((c) => (
            <Fragment key={c.name}>
              <tr>
                <td>
                  <Link to={collectionLink(c.name)}>{c.name}</Link>
                </td>
                <td className="mono">
                  {c.embedding_provider}:{c.embedding_model}
                </td>
                <td className="num">{c.dimension}</td>
                <td className="num">{formatCount(c.document_count)}</td>
                <td className="num">{formatCount(c.chunk_count)}</td>
                <td>{formatDateTime(c.created_at)}</td>
                <td>
                  <button
                    type="button"
                    className="ghost"
                    aria-label={`Delete ${c.name}`}
                    onClick={() => setDeleting(c.name)}
                  >
                    Delete
                  </button>
                </td>
              </tr>
              {deleting === c.name && (
                <tr>
                  <td colSpan={7}>
                    <ConfirmByName
                      name={c.name}
                      action="Delete collection"
                      consequence={`Deleting ${c.name} removes all of its documents, chunks and vectors.`}
                      pending={remove.isPending}
                      onConfirm={() => confirmDelete(c.name)}
                      onCancel={() => setDeleting(null)}
                    />
                  </td>
                </tr>
              )}
            </Fragment>
          ))}
        </tbody>
      </table>
    );
  }

  return (
    <>
      <div className="page-header">
        <h1>Collections</h1>
      </div>
      <CreateCollectionForm />
      {remove.isError && <ErrorNotice error={remove.error} />}
      {body}
    </>
  );
}
