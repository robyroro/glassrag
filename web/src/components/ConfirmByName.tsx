import { useId, useState, type FormEvent } from "react";

/** Destructive confirmation: the user types `name` before `action` runs. */
export function ConfirmByName({
  name,
  action,
  consequence,
  pending = false,
  onConfirm,
  onCancel,
}: {
  name: string;
  action: string;
  consequence: string;
  pending?: boolean;
  onConfirm: () => void;
  onCancel: () => void;
}) {
  const id = useId();
  const [typed, setTyped] = useState("");
  const matches = typed === name;

  function submit(event: FormEvent) {
    event.preventDefault();
    if (matches && !pending) {
      onConfirm();
    }
  }

  return (
    <form className="confirm" onSubmit={submit}>
      <p>{consequence} This can't be undone.</p>
      <label htmlFor={id}>Type {name} to confirm</label>
      <input
        id={id}
        value={typed}
        autoComplete="off"
        spellCheck={false}
        onChange={(event) => setTyped(event.target.value)}
      />
      <button type="submit" className="danger" disabled={!matches || pending}>
        {action}
      </button>
      <button type="button" onClick={onCancel}>
        Cancel
      </button>
    </form>
  );
}
