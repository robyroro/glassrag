import type { IngestionJob, IngestionJobStatus } from "../api/types";

export const STALLED_AFTER_MS = 60_000;

export function isFinal(status: IngestionJobStatus): boolean {
  return status === "completed" || status === "failed";
}

/**
 * Jobs are stored in SQLite, but a job interrupted by a server restart stays queued or running.
 * One that has not changed for a minute is shown as stalled.
 */
export function isStalled(job: IngestionJob, now: number = Date.now()): boolean {
  if (isFinal(job.status)) {
    return false;
  }
  const updated = Date.parse(job.updated_at);
  return Number.isFinite(updated) && now - updated > STALLED_AFTER_MS;
}
