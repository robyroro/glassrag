/**
 * Against a real server: set RAG_ENGINE_URL (CI starts tests/e2e/serve_console.py, which runs
 * offline with a scripted generator). Skipped otherwise.
 */
import { describe, expect, it } from "vitest";

import { ApiError, RagEngineClient } from "../src/index.js";
import type { QueryEvent } from "../src/index.js";

const baseUrl = process.env.RAG_ENGINE_URL;
const DOC = "# Errors\n\nECONNRESET means the connection was reset by the peer.\n";
const SET = '{"id": "reset", "question": "What does ECONNRESET mean?", "relevant": ["errors.md"]}\n';

describe.skipIf(!baseUrl)("against a server", () => {
  const client = new RagEngineClient({ baseUrl, apiKey: process.env.RAG_ENGINE_API_KEY ?? null });
  const collection = `sdk-${Date.now().toString(36)}`;

  it("covers the main workflow", async () => {
    expect((await client.health()).status).toBe("ok");
    expect((await client.ready()).status).toBe("ready");
    expect((await client.models()).embedding.dimension).toBeGreaterThan(0);

    await client.collections.create(collection);
    const names: string[] = [];
    for await (const info of client.collections.iter()) {
      names.push(info.name);
    }
    expect(names).toContain(collection);

    const job = await client.ingestion.upload(collection, [{ name: "errors.md", data: DOC, type: "text/markdown" }], {
      metadata: { team: "net" },
      wait: true,
    });
    expect(job.status).toBe("completed");
    expect((await client.ingestion.wait(job)).items[0]?.status).toBe("indexed");

    const page = await client.documents.list(collection, { query: "errors" });
    const document = page.items[0];
    expect(document?.metadata).toMatchObject({ team: "net" });
    const id = document?.id ?? "";
    expect((await client.documents.chunks(collection, id)).length).toBeGreaterThan(0);
    const updated = await client.documents.updateMetadata(collection, id, { set: { tier: 1 }, remove: ["team"] });
    expect(updated.metadata).toMatchObject({ tier: 1 });
    expect(updated.metadata).not.toHaveProperty("team");
    expect((await client.documents.setAccessGroups(collection, id, ["ops"])).access_groups).toEqual(["ops"]);
    await client.documents.setAccessGroups(collection, id, []);

    const retrieval = await client.retrieve("ECONNRESET", collection, { top_k: 3 });
    expect(retrieval.hits[0]?.chunk.metadata.document_id).toBe(id);

    const answer = await client.query("What does ECONNRESET mean?", collection);
    expect(answer.status).toBe("answered");
    expect(answer.citations.length).toBeGreaterThan(0);

    const stream = await client.queryStream("What does ECONNRESET mean?", collection);
    const types = new Set<QueryEvent["type"]>();
    for await (const event of stream) {
      types.add(event.type);
    }
    expect([...types]).toEqual(expect.arrayContaining(["retrieval", "context", "delta", "answer"]));
    expect(stream.answer?.text).toBe(stream.text);

    const usage = await client.usage();
    expect(usage.used).toHaveProperty("queries");
    expect(Object.keys((await client.metrics()).routes).length).toBeGreaterThan(0);

    const created = await client.evaluation.uploadSet(collection, "smoke", { name: "set.jsonl", data: SET });
    expect(created.item_count).toBe(1);
    const run = await client.evaluation.wait(await client.evaluation.startRun(collection, created.id, { k_values: [1, 5] }), {
      waitTimeoutMs: 60_000,
      intervalMs: 200,
    });
    expect(run.status).toBe("completed");
    const results = await client.evaluation.results(collection, run.id);
    expect(results.total).toBe(1);
    const second = await client.evaluation.wait(await client.evaluation.startRun(collection, created.id), {
      waitTimeoutMs: 60_000,
      intervalMs: 200,
    });
    expect((await client.evaluation.compare(collection, run.id, second.id)).set_id).toBe(created.id);
    await client.evaluation.deleteRun(collection, second.id);
    await client.evaluation.deleteSet(collection, created.id);

    expect((await client.documents.delete(collection, id)).document_id).toBe(id);
    await client.collections.delete(collection);
    const missing = await client.collections.get(collection).catch((error: unknown) => error);
    expect(missing).toBeInstanceOf(ApiError);
    expect((missing as ApiError).code).toBe("collection_not_found");
  });
});
