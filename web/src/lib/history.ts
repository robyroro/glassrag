import type { PlaygroundParams } from "./playgroundParams";

/** The last queries run in the Playground: parameters only, never answers or the API key. */

export interface HistoryEntry {
  params: PlaygroundParams;
  at: string;
}

const STORAGE_KEY = "rag-engine.query-history";
export const HISTORY_LIMIT = 20;

export function readHistory(): HistoryEntry[] {
  try {
    const value: unknown = JSON.parse(localStorage.getItem(STORAGE_KEY) ?? "[]");
    return Array.isArray(value) ? (value as HistoryEntry[]) : [];
  } catch {
    return [];
  }
}

export function addToHistory(params: PlaygroundParams, now: Date = new Date()): HistoryEntry[] {
  const key = JSON.stringify(params);
  const entries = [
    { params, at: now.toISOString() },
    ...readHistory().filter((entry) => JSON.stringify(entry.params) !== key),
  ].slice(0, HISTORY_LIMIT);
  try {
    localStorage.setItem(STORAGE_KEY, JSON.stringify(entries));
  } catch {
    // Storage full or unavailable: history is a convenience, not a requirement.
  }
  return entries;
}

export function clearHistory(): void {
  localStorage.removeItem(STORAGE_KEY);
}
