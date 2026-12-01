import type { HistoryEntry } from "../lib/history";
import type { PlaygroundParams } from "../lib/playgroundParams";
import { formatDateTime } from "../lib/format";

export function QueryHistory({
  entries,
  collection,
  onPick,
  onClear,
}: {
  entries: HistoryEntry[];
  collection: string;
  onPick: (params: PlaygroundParams) => void;
  onClear: () => void;
}) {
  const mine = entries.filter((entry) => entry.params.collection === collection);
  if (mine.length === 0) {
    return null;
  }
  return (
    <section aria-labelledby="history-title">
      <div className="page-header">
        <h2 id="history-title">Recent queries</h2>
        <button type="button" className="ghost" onClick={onClear}>
          Clear history
        </button>
      </div>
      <ul className="history-list">
        {mine.map((entry) => (
          <li key={`${entry.at}-${entry.params.question}`}>
            <button
              type="button"
              className="ghost"
              aria-label={`Run again: ${entry.params.question}`}
              onClick={() => onPick(entry.params)}
            >
              {entry.params.question}
            </button>
            <span className="hint">
              {entry.params.kind} · {formatDateTime(entry.at)}
            </span>
          </li>
        ))}
      </ul>
    </section>
  );
}
