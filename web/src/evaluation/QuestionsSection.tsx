import type { EvalItem } from "../api/types";
import { StatusBadge } from "../components/StatusBadge";
import { formatRelevant } from "../lib/evaluation";
import { formatCount } from "../lib/format";

export function QuestionsSection({ items }: { items: EvalItem[] }) {
  return (
    <details className="collapsible">
      <summary>Questions ({formatCount(items.length)})</summary>
      <table className="data-table">
        <caption className="visually-hidden">Questions in the set</caption>
        <thead>
          <tr>
            <th scope="col">ID</th>
            <th scope="col">Question</th>
            <th scope="col">Relevant documents</th>
            <th scope="col">Reference answers</th>
          </tr>
        </thead>
        <tbody>
          {items.map((item) => (
            <tr key={item.id}>
              <td className="mono">{item.id}</td>
              <td>{item.question}</td>
              <td>
                {item.answerable ? (
                  formatRelevant(item.relevant)
                ) : (
                  <StatusBadge tone="neutral">Unanswerable</StatusBadge>
                )}
              </td>
              <td>{item.answers.join(" | ")}</td>
            </tr>
          ))}
        </tbody>
      </table>
    </details>
  );
}
