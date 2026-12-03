/** Metadata edited as typed rows, and the patch that turns old metadata into new. */
import type { MetadataValue } from "../api/types";

export type ValueType = "text" | "number" | "boolean" | "null";

export interface MetadataRow {
  /** Stable identity for React lists; not sent to the server. */
  id: number;
  key: string;
  type: ValueType;
  value: string;
}

export interface MetadataPatch {
  set: Record<string, MetadataValue>;
  remove: string[];
}

export type RowErrors = Record<number, string>;

const KEY_PATTERN = /^[A-Za-z_][A-Za-z0-9_-]{0,63}$/;
const RESERVED = new Set(["document_id"]);

let nextId = 1;

export function newRow(key = "", type: ValueType = "text", value = ""): MetadataRow {
  return { id: nextId++, key, type, value };
}

export function rowFromValue(key: string, value: MetadataValue): MetadataRow {
  if (value === null) {
    return newRow(key, "null");
  }
  if (typeof value === "boolean") {
    return newRow(key, "boolean", String(value));
  }
  if (typeof value === "number") {
    return newRow(key, "number", String(value));
  }
  return newRow(key, "text", value);
}

export function rowsFromMetadata(metadata: Record<string, MetadataValue>): MetadataRow[] {
  return Object.entries(metadata).map(([key, value]) => rowFromValue(key, value));
}

export function keyError(key: string): string | null {
  if (!KEY_PATTERN.test(key)) {
    return "Use letters, digits, _ or -, starting with a letter or _ (at most 64).";
  }
  if (RESERVED.has(key)) {
    return `"${key}" is reserved.`;
  }
  return null;
}

/** The row's value, or an error message when it does not fit its type. */
export function parseRow(row: MetadataRow): { value: MetadataValue } | { error: string } {
  switch (row.type) {
    case "null":
      return { value: null };
    case "boolean":
      if (row.value === "true" || row.value === "false") {
        return { value: row.value === "true" };
      }
      return { error: "Choose true or false." };
    case "number": {
      const number = Number(row.value);
      if (row.value.trim() === "" || !Number.isFinite(number)) {
        return { error: "Enter a number." };
      }
      return { value: number };
    }
    case "text":
      return { value: row.value };
  }
}

/** Validate rows and collect their values; every invalid row gets an error. */
export function readRows(rows: MetadataRow[]): {
  values: Record<string, MetadataValue>;
  errors: RowErrors;
} {
  const values: Record<string, MetadataValue> = {};
  const errors: RowErrors = {};
  const seen = new Set<string>();
  for (const row of rows) {
    const key = row.key.trim();
    const problem = keyError(key) ?? (seen.has(key) ? `"${key}" appears twice.` : null);
    if (problem) {
      errors[row.id] = problem;
      continue;
    }
    seen.add(key);
    const parsed = parseRow(row);
    if ("error" in parsed) {
      errors[row.id] = parsed.error;
      continue;
    }
    values[key] = parsed.value;
  }
  return { values, errors };
}

/** The patch from `original` to the metadata the rows describe: changed keys and dropped keys. */
export function diffPatch(
  original: Record<string, MetadataValue>,
  values: Record<string, MetadataValue>,
): MetadataPatch {
  const set: Record<string, MetadataValue> = {};
  for (const [key, value] of Object.entries(values)) {
    if (!(key in original) || original[key] !== value) {
      set[key] = value;
    }
  }
  const remove = Object.keys(original).filter((key) => !(key in values));
  return { set, remove };
}

export function isEmptyPatch(patch: MetadataPatch): boolean {
  return Object.keys(patch.set).length === 0 && patch.remove.length === 0;
}

/** Comma- or whitespace-separated keys, without blanks or repeats. */
export function parseKeyList(text: string): string[] {
  return [...new Set(text.split(/[\s,]+/).filter(Boolean))];
}
