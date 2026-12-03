import type { MetadataRow, RowErrors, ValueType } from "../lib/metadataValues";
import { newRow } from "../lib/metadataValues";

const TYPES: Array<[ValueType, string]> = [
  ["text", "Text"],
  ["number", "Number"],
  ["boolean", "True/false"],
  ["null", "Null"],
];

interface MetadataEditorProps {
  legend: string;
  rows: MetadataRow[];
  errors: RowErrors;
  onChange: (rows: MetadataRow[]) => void;
}

/** Rows of key, type and value. Each value keeps its type, so "007" can stay text. */
export function MetadataEditor({ legend, rows, errors, onChange }: MetadataEditorProps) {
  function update(id: number, change: Partial<MetadataRow>) {
    onChange(
      rows.map((row) => {
        if (row.id !== id) {
          return row;
        }
        const next = { ...row, ...change };
        if (change.type === "boolean" && next.value !== "true" && next.value !== "false") {
          next.value = "true";
        }
        return next;
      }),
    );
  }

  return (
    <fieldset className="metadata-editor">
      <legend>{legend}</legend>
      {rows.length === 0 && <p className="hint">No fields.</p>}
      <ul>
        {rows.map((row, index) => {
          const name = row.key.trim() || `field ${index + 1}`;
          const errorId = `metadata-error-${row.id}`;
          const invalid = errors[row.id] !== undefined;
          return (
            <li key={row.id}>
              <input
                aria-label={`Key of ${name}`}
                className="mono"
                value={row.key}
                placeholder="key"
                aria-invalid={invalid || undefined}
                aria-describedby={invalid ? errorId : undefined}
                onChange={(event) => update(row.id, { key: event.target.value })}
              />
              <select
                aria-label={`Type of ${name}`}
                value={row.type}
                onChange={(event) => update(row.id, { type: event.target.value as ValueType })}
              >
                {TYPES.map(([value, label]) => (
                  <option key={value} value={value}>
                    {label}
                  </option>
                ))}
              </select>
              {row.type === "boolean" ? (
                <select
                  aria-label={`Value of ${name}`}
                  value={row.value}
                  onChange={(event) => update(row.id, { value: event.target.value })}
                >
                  <option value="true">true</option>
                  <option value="false">false</option>
                </select>
              ) : row.type === "null" ? (
                <span className="metadata-null mono">null</span>
              ) : (
                <input
                  aria-label={`Value of ${name}`}
                  inputMode={row.type === "number" ? "decimal" : undefined}
                  value={row.value}
                  onChange={(event) => update(row.id, { value: event.target.value })}
                />
              )}
              <button
                type="button"
                className="ghost"
                aria-label={`Remove ${name}`}
                onClick={() => onChange(rows.filter((r) => r.id !== row.id))}
              >
                Remove
              </button>
              {invalid && (
                <p id={errorId} className="field-error">
                  {errors[row.id]}
                </p>
              )}
            </li>
          );
        })}
      </ul>
      <button type="button" onClick={() => onChange([...rows, newRow()])}>
        Add field
      </button>
    </fieldset>
  );
}
