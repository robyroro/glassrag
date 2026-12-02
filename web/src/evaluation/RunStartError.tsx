import { ApiError } from "../api/errors";
import { ErrorNotice } from "../components/ErrorNotice";

/** Why a run did not start, with what to do about it. */
export function RunStartError({ error }: { error: unknown }) {
  if (error instanceof ApiError && error.code === "evaluation_busy") {
    return (
      <div role="alert" className="notice notice-error">
        <p className="notice-title">Another evaluation is running on this server.</p>
        <p className="notice-meta">
          One run can be in progress at a time, across all collections. Wait for it to finish or
          cancel it, then start this one.
        </p>
      </div>
    );
  }
  if (error instanceof ApiError && error.code === "configuration_error") {
    return (
      <div role="alert" className="notice notice-error">
        <p className="notice-title">No generation model is configured, so answers can't be evaluated.</p>
        <p className="notice-meta">Run without Evaluate answers, or configure [generation] on the server.</p>
      </div>
    );
  }
  return <ErrorNotice error={error} />;
}
