import { expect, test } from "@playwright/test";
import { collectErrors } from "./helpers";

test("ask a question and follow a citation to its passage", async ({ page, request }) => {
  const errors = collectErrors(page);
  const name = `pg-${Date.now()}`;
  expect((await request.post("/api/v1/collections", { data: { name } })).status()).toBe(201);
  const upload = await request.post("/api/v1/ingestion?wait=true", {
    multipart: {
      collection: name,
      files: {
        name: "errors.md",
        mimeType: "text/markdown",
        buffer: Buffer.from("# Errors\n\nECONNRESET means the peer reset the TCP connection.\n"),
      },
    },
  });
  expect(upload.status()).toBe(200);

  await page.goto(`/ui/playground?collection=${name}`);
  const question = page.getByLabel("Question");
  await question.fill("What does ECONNRESET mean?");
  await question.press("Control+Enter");

  const answer = page.getByRole("region", { name: "Answer" });
  await expect(answer).toContainText("The peer reset the connection");
  await expect(answer.getByText("Answered")).toBeVisible();
  await answer.getByRole("button", { name: "Citation 1" }).click();

  const evidence = page.getByRole("region", { name: "Evidence" });
  await expect(evidence.locator("mark")).toContainText(
    "ECONNRESET means the peer reset the TCP connection.",
  );
  await expect(
    page.getByRole("region", { name: "Trace" }).getByRole("table", { name: "Retrieval stages" }),
  ).toBeVisible();

  await page.getByLabel("Retrieval", { exact: true }).check();
  await page.getByRole("button", { name: "Run", exact: true }).click();
  const hits = page.getByRole("list", { name: "Retrieved chunks" });
  await expect(hits.getByRole("button").first()).toContainText("Errors");
  await expect(
    page.getByRole("button", { name: "Run again: What does ECONNRESET mean?" }).first(),
  ).toBeVisible();

  await request.delete(`/api/v1/collections/${name}`);
  expect(errors).toEqual([]);
});
