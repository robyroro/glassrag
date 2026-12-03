import { useState } from "react";
import { usePatchDocument } from "../api/queries";
import type { MetadataValue } from "../api/types";
import {
  type MetadataRow,
  type RowErrors,
  diffPatch,
  isEmptyPatch,
  readRows,
  rowsFromMetadata,
} from "../lib/metadataValues";
import { ErrorNotice } from "./ErrorNotice";
import { MetadataEditor } from "./MetadataEditor";

function display(value: MetadataValue): string {
  return value === null ? "null" : String(value);
}

interface MetadataSectionProps {
  collection: string;
  documentId: string;
  metadata: Record<string, MetadataValue>;
}

/** A document's metadata, editable in place; saving sends only what changed. */
export function MetadataSection({ collection, documentId, metadata }: MetadataSectionProps) {
  const patch = usePatchDocument(collection, documentId);
  const [rows, setRows] = useState<MetadataRow[] | null>(null);
  const [errors, setErrors] = useState<RowErrors>({});
  const [unchanged, setUnchanged] = useState(false);
  const entries = Object.entries(metadata);

  function edit() {
    patch.reset();
    setErrors({});
    setUnchanged(false);
    setRows(rowsFromMetadata(metadata));
  }

  function save(current: MetadataRow[]) {
    const read = readRows(current);
    setErrors(read.errors);
    if (Object.keys(read.errors).length > 0) {
      return;
    }
    const change = diffPatch(metadata, read.values);
    if (isEmptyPatch(change)) {
      setUnchanged(true);
      return;
    }
    patch.mutate(change, { onSuccess: () => setRows(null) });
  }

  return (
    <section aria-labelledby="metadata-title">
      <div className="page-header">
        <h2 id="metadata-title">Metadata</h2>
        {rows === null && (
          <button type="button" onClick={edit}>
            Edit metadata
          </button>
        )}
      </div>
      {rows === null ? (
        entries.length === 0 ? (
          <p className="hint">No metadata.</p>
        ) : (
          <table className="details-table">
            <caption className="visually-hidden">Metadata</caption>
            <tbody>
              {entries.map(([key, value]) => (
                <tr key={key}>
                  <th scope="row" className="mono">
                    {key}
                  </th>
                  <td>{display(value)}</td>
                </tr>
              ))}
            </tbody>
          </table>
        )
      ) : (
        <form
          onSubmit={(event) => {
            event.preventDefault();
            save(rows);
          }}
        >
          <MetadataEditor
            legend="Metadata fields"
            rows={rows}
            errors={errors}
            onChange={(next) => {
              setUnchanged(false);
              setRows(next);
            }}
          />
          <p className="hint">
            Changes apply to filters at once; the document is not re-indexed. Uploading changed
            content again replaces this metadata with the upload's.
          </p>
          {unchanged && <p className="hint">Nothing changed.</p>}
          {patch.isError && <ErrorNotice error={patch.error} />}
          <div className="form-actions">
            <button type="submit" disabled={patch.isPending}>
              Save metadata
            </button>
            <button type="button" className="ghost" onClick={() => setRows(null)}>
              Cancel
            </button>
          </div>
        </form>
      )}
    </section>
  );
}
