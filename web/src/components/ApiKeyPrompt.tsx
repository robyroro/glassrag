import { useQueryClient } from "@tanstack/react-query";
import { useState, type FormEvent } from "react";
import { setApiKey } from "../lib/apiKey";

export function ApiKeyPrompt({ onSaved }: { onSaved: () => void }) {
  const client = useQueryClient();
  const [value, setValue] = useState("");
  const [error, setError] = useState<string | null>(null);

  function submit(event: FormEvent) {
    event.preventDefault();
    if (!value.trim()) {
      setError("Enter the API key for this server.");
      return;
    }
    setApiKey(value);
    onSaved();
    void client.invalidateQueries();
  }

  return (
    <form className="api-key-prompt" onSubmit={submit} aria-labelledby="api-key-title">
      <p id="api-key-title">This server requires an API key.</p>
      <label htmlFor="api-key">API key</label>
      <input
        id="api-key"
        type="password"
        autoComplete="off"
        value={value}
        aria-invalid={error ? true : undefined}
        aria-describedby={error ? "api-key-error" : "api-key-help"}
        onChange={(event) => {
          setValue(event.target.value);
          setError(null);
        }}
      />
      <span id="api-key-help" className="hint">
        Kept in this tab only and sent as X-API-Key.
      </span>
      {error && (
        <span id="api-key-error" role="alert" className="error">
          {error}
        </span>
      )}
      <button type="submit" className="primary">
        Save key
      </button>
    </form>
  );
}
