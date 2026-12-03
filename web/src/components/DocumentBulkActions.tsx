import { useState } from "react";
import { useDeleteDocuments, usePatchDocuments } from "../api/queries";
import type { BulkDeleteReport, MetadataUpdateReport } from "../api/types";
import { formatCount } from "../lib/format";
import {
  type MetadataRow,
  type RowErrors,
  keyError,
  newRow,
  parseKeyList,
  readRows,
} from "../lib/metadataValues";
import { ErrorNotice } from "./ErrorNotice";
import { MetadataEditor } from "./MetadataEditor";

type Panel = "none" | "metadata" | "delete";

export type BulkOutcome =
  | { kind: "updated"; report: MetadataUpdateReport }
  | { kind: "deleted"; report: BulkDeleteReport };

function plural(count: number, word: string): string {
  return `${formatCount(count)} ${word}${count === 1 ? "" : "s"}`;
}

export function describeOutcome(outcome: BulkOutcome): string {
  const missing = outcome.report.missing.length;
  const tail = missing ? `; ${plural(missing, "document")} no longer existed` : "";
  if (outcome.kind === "updated") {
    return `Updated metadata on ${plural(outcome.report.updated.length, "document")}${tail}.`;
  }
  const chunks = outcome.report.deleted.reduce((sum, d) => sum + d.chunks_removed, 0);
  return `Deleted ${plural(outcome.report.deleted.length, "document")} (${plural(chunks, "chunk")})${tail}.`;
}

interface DocumentBulkActionsProps {
  collection: string;
  selected: string[];
  onClear: () => void;
  onDone: (outcome: BulkOutcome) => void;
}

/** The toolbar shown while documents are selected: edit their metadata or delete them. */
export function DocumentBulkActions({
  collection,
  selected,
  onClear,
  onDone,
}: DocumentBulkActionsProps) {
  const patch = usePatchDocuments(collection);
  const remove = useDeleteDocuments(collection);
  const [panel, setPanel] = useState<Panel>("none");
  const [rows, setRows] = useState<MetadataRow[]>(() => [newRow()]);
  const [removeKeys, setRemoveKeys] = useState("");
  const [errors, setErrors] = useState<RowErrors>({});
  const [formError, setFormError] = useState<string | null>(null);
  const count = selected.length;

  function open(next: Panel) {
    patch.reset();
    remove.reset();
    setFormError(null);
    setErrors({});
    setPanel(next);
  }

  function applyMetadata() {
    const filled = rows.filter((row) => row.key.trim() !== "" || row.value !== "");
    const read = readRows(filled);
    setErrors(read.errors);
    const keys = parseKeyList(removeKeys);
    const badKey = keys.map((key) => keyError(key)).find(Boolean);
    const both = keys.filter((key) => key in read.values);
    let problem: string | null = null;
    if (badKey) {
      problem = `Keys to remove: ${badKey}`;
    } else if (both.length > 0) {
      problem = `Set or remove each key, not both: ${both.join(", ")}.`;
    } else if (Object.keys(read.values).length === 0 && keys.length === 0) {
      problem = "Add a field to set or a key to remove.";
    }
    setFormError(problem);
    if (problem || Object.keys(read.errors).length > 0) {
      return;
    }
    patch.mutate(
      { ids: selected, patch: { set: read.values, remove: keys } },
      {
        onSuccess: (report) => {
          setPanel("none");
          setRows([newRow()]);
          setRemoveKeys("");
          onDone({ kind: "updated", report });
        },
      },
    );
  }

  return (
    <>
      <div className="selection-bar" role="toolbar" aria-label="Selected documents">
        <span>{plural(count, "document")} selected</span>
        <button type="button" onClick={() => open(panel === "metadata" ? "none" : "metadata")}>
          Edit metadata
        </button>
        <button type="button" onClick={() => open(panel === "delete" ? "none" : "delete")}>
          Delete
        </button>
        <button type="button" className="ghost" onClick={onClear}>
          Clear selection
        </button>
      </div>
      {panel === "metadata" && (
        <form
          className="bulk-panel"
          aria-label="Edit metadata of selected documents"
          onSubmit={(event) => {
            event.preventDefault();
            applyMetadata();
          }}
        >
          <MetadataEditor
            legend={`Fields to set on ${plural(count, "document")}`}
            rows={rows}
            errors={errors}
            onChange={setRows}
          />
          <label>
            Keys to remove
            <input
              className="mono"
              value={removeKeys}
              placeholder="draft, reviewer"
              onChange={(event) => setRemoveKeys(event.target.value)}
            />
          </label>
          <p className="hint">Other keys stay as they are. Documents are not re-indexed.</p>
          {formError && <p className="field-error">{formError}</p>}
          {patch.isError && <ErrorNotice error={patch.error} />}
          <div className="form-actions">
            <button type="submit" disabled={patch.isPending}>
              Apply to {plural(count, "document")}
            </button>
            <button type="button" className="ghost" onClick={() => setPanel("none")}>
              Cancel
            </button>
          </div>
        </form>
      )}
      {panel === "delete" && (
        <div className="confirm">
          <p>
            Delete {plural(count, "document")} with their chunks and vectors? This can't be
            undone.
          </p>
          <button
            type="button"
            className="danger"
            disabled={remove.isPending}
            onClick={() =>
              remove.mutate(selected, {
                onSuccess: (report) => {
                  setPanel("none");
                  onDone({ kind: "deleted", report });
                },
              })
            }
          >
            Yes, delete {plural(count, "document")}
          </button>
          <button type="button" onClick={() => setPanel("none")}>
            Cancel
          </button>
          {remove.isError && <ErrorNotice error={remove.error} />}
        </div>
      )}
    </>
  );
}
