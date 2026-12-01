import { ApiError } from "../api/errors";
import { CopyButton } from "./CopyButton";

const TITLES: Record<string, string> = {
  network_error: "Can't reach the server",
  rate_limited: "Rate limited, retry in a moment",
};

export function ErrorNotice({ error, onRetry }: { error: unknown; onRetry?: () => void }) {
  const api = error instanceof ApiError ? error : null;
  const message = error instanceof Error ? error.message : String(error);
  const title = (api && TITLES[api.code]) ?? message;
  return (
    <div role="alert" className="notice notice-error">
      <p className="notice-title">{title}</p>
      {api && (
        <p className="notice-meta">
          <code className="mono">{api.code}</code>
          {api.requestId && (
            <>
              {" · Request ID "}
              <code className="mono">{api.requestId}</code>
              <CopyButton text={api.requestId} label="Copy request ID" />
            </>
          )}
        </p>
      )}
      {onRetry && (
        <button type="button" onClick={onRetry}>
          Try again
        </button>
      )}
    </div>
  );
}
