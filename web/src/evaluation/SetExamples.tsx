const JSONL = `{"id": "reset", "question": "What does ECONNRESET mean?", "relevant": ["errors.md"], "answers": ["the peer reset the connection"]}
{"question": "Which timeout applies to uploads?", "relevant": {"limits.md": 2, "faq.md": 1}}
{"question": "What is the office wifi password?", "answerable": false}`;

const CSV = `id,question,relevant,answers,answerable
reset,What does ECONNRESET mean?,errors.md,the peer reset the connection,true
,Which timeout applies to uploads?,limits.md:2;faq.md,,
,What is the office wifi password?,,,false`;

export function SetExamples() {
  return (
    <div className="set-examples">
      <p>
        Each question names the documents that should come back, by file name. Grades from 1 to
        10 are optional. A question marked unanswerable checks that the answer abstains.
      </p>
      <h3>JSON Lines</h3>
      <pre className="mono">{JSONL}</pre>
      <h3>CSV</h3>
      <pre className="mono">{CSV}</pre>
    </div>
  );
}
