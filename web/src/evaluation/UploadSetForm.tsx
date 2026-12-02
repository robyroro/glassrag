import { useId, useRef, useState, type FormEvent } from "react";
import { Link } from "react-router";
import { useUploadEvalSet } from "../api/evaluation";
import { ApiError } from "../api/errors";
import type { EvalSetCreated } from "../api/types";
import { ErrorNotice } from "../components/ErrorNotice";
import { evalLink, plural } from "../lib/evaluation";

interface Problem {
  line: number | null;
  message: string;
}

function problemsOf(error: unknown): Problem[] | null {
  if (!(error instanceof ApiError) || error.code !== "eval_set_rejected" || !Array.isArray(error.details)) {
    return null;
  }
  return error.details.filter(
    (p): p is Problem => typeof p === "object" && p !== null && "message" in p,
  );
}

function Rejected({ problems }: { problems: Problem[] }) {
  return (
    <div role="alert" className="notice notice-error">
      <p className="notice-title">The file was not accepted. Fix these problems and upload it again.</p>
      <ul className="problem-list" aria-label="Problems in the file">
        {problems.map((p, i) => (
          <li key={i}>
            {p.line === null ? "File" : `Line ${p.line}`}: {p.message}
          </li>
        ))}
      </ul>
    </div>
  );
}

function Uploaded({ set, collection }: { set: EvalSetCreated; collection: string }) {
  const missing = set.missing_documents;
  return (
    <div role="status" className={`notice${missing.length > 0 ? " notice-warning" : ""}`}>
      <p className="notice-title">
        Uploaded{" "}
        <Link to={evalLink(`/evaluation/sets/${encodeURIComponent(set.id)}`, collection)}>{set.name}</Link>{" "}
        with {plural(set.item_count, "question")}.
      </p>
      {missing.length > 0 && (
        <>
          <p className="notice-meta">
            {missing.length === 1
              ? "1 judged document is not in the collection."
              : `${missing.length} judged documents are not in the collection.`}{" "}
            They still count as relevant, so recall stays lower until they are uploaded.
          </p>
          <ul className="missing-list" aria-label="Documents missing from the collection">
            {missing.map((m) => (
              <li key={m.source_key}>
                <span className="mono">{m.source_key}</span>, cited by {m.item_ids.join(", ")}
              </li>
            ))}
          </ul>
        </>
      )}
    </div>
  );
}

export function UploadSetForm({ collection }: { collection: string }) {
  const upload = useUploadEvalSet(collection);
  const id = useId();
  const fileRef = useRef<HTMLInputElement>(null);
  const [name, setName] = useState("");
  const [description, setDescription] = useState("");
  const [file, setFile] = useState<File | null>(null);
  const [localError, setLocalError] = useState<string | null>(null);
  const problems = problemsOf(upload.error);

  function submit(event: FormEvent) {
    event.preventDefault();
    if (!name.trim()) {
      setLocalError("Enter a name for the set.");
      return;
    }
    if (!file) {
      setLocalError("Choose a JSONL or CSV file.");
      return;
    }
    setLocalError(null);
    upload.mutate(
      { name: name.trim(), description: description.trim(), file },
      {
        onSuccess: () => {
          setName("");
          setDescription("");
          setFile(null);
          if (fileRef.current) {
            fileRef.current.value = "";
          }
        },
      },
    );
  }

  return (
    <section aria-labelledby={`${id}-title`}>
      <h2 id={`${id}-title`}>Upload set</h2>
      <form className="form-grid" onSubmit={submit} noValidate>
        <label htmlFor={`${id}-name`}>Name</label>
        <input
          id={`${id}-name`}
          value={name}
          maxLength={100}
          autoComplete="off"
          onChange={(event) => setName(event.target.value)}
        />
        <label htmlFor={`${id}-description`}>Description (optional)</label>
        <input
          id={`${id}-description`}
          value={description}
          maxLength={1000}
          autoComplete="off"
          onChange={(event) => setDescription(event.target.value)}
        />
        <label htmlFor={`${id}-file`}>File</label>
        <input
          id={`${id}-file`}
          ref={fileRef}
          type="file"
          accept=".jsonl,.csv"
          onChange={(event) => {
            setFile(event.target.files?.[0] ?? null);
            upload.reset();
          }}
        />
        <p className="hint form-wide">
          JSON Lines or CSV, up to 1,000 questions unless the server allows more. Sets can't be
          edited: upload a new set to change one.
        </p>
        <div className="form-wide">
          <button type="submit" className="primary" disabled={upload.isPending}>
            Upload set
          </button>
        </div>
      </form>
      {localError && (
        <p role="alert" className="field-error">
          {localError}
        </p>
      )}
      {problems ? <Rejected problems={problems} /> : upload.isError && <ErrorNotice error={upload.error} />}
      {upload.isSuccess && <Uploaded set={upload.data} collection={collection} />}
    </section>
  );
}
