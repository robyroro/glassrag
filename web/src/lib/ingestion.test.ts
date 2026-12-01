// @vitest-environment node
import { expect, test } from "vitest";
import type { IngestionJob } from "../api/types";
import { isFinal, isStalled, STALLED_AFTER_MS } from "./ingestion";

function job(status: IngestionJob["status"], updatedAt: string): IngestionJob {
  return {
    id: "j1",
    collection: "docs",
    status,
    total: 2,
    processed: 1,
    items: [],
    created_at: updatedAt,
    updated_at: updatedAt,
  };
}

test("completed and failed are final", () => {
  expect(isFinal("completed")).toBe(true);
  expect(isFinal("failed")).toBe(true);
  expect(isFinal("running")).toBe(false);
  expect(isFinal("queued")).toBe(false);
});

test("a running job with no update for 60 seconds is stalled", () => {
  const now = Date.parse("2026-12-01T10:01:01Z");
  expect(STALLED_AFTER_MS).toBe(60_000);
  expect(isStalled(job("running", "2026-12-01T10:00:00Z"), now)).toBe(true);
  expect(isStalled(job("running", "2026-12-01T10:00:30Z"), now)).toBe(false);
  expect(isStalled(job("queued", "2026-12-01T09:00:00Z"), now)).toBe(true);
  expect(isStalled(job("completed", "2026-12-01T09:00:00Z"), now)).toBe(false);
});
