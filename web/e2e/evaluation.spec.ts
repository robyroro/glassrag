import { expect, test } from "@playwright/test";
import { collectErrors } from "./helpers";

const DOCS: Record<string, string> = {
  "errors.md": "# Errors\n\nECONNRESET means the peer reset the TCP connection.\n",
  "timeouts.md": "# Timeouts\n\nETIMEDOUT means the peer did not answer in time.\n",
};

const SET = [
  { id: "reset", question: "What does ECONNRESET mean?", relevant: ["errors.md"] },
  { id: "timeout", question: "What does ETIMEDOUT mean?", relevant: { "timeouts.md": 1, "gone.md": 2 } },
]
  .map((item) => JSON.stringify(item))
  .join("\n");

test("upload a set, run it twice, read a run's results and compare the runs", async ({ page, request }) => {
  test.setTimeout(90_000);
  const errors = collectErrors(page);
  const name = `ev-${Date.now()}`;
  expect((await request.post("/api/v1/collections", { data: { name } })).status()).toBe(201);
  for (const [file, text] of Object.entries(DOCS)) {
    const upload = await request.post("/api/v1/ingestion?wait=true", {
      multipart: {
        collection: name,
        files: { name: file, mimeType: "text/markdown", buffer: Buffer.from(text) },
      },
    });
    expect(upload.status()).toBe(200);
  }

  await page.goto(`/ui/evaluation?collection=${name}`);
  await page.getByLabel("Name", { exact: true }).fill("smoke");
  await page.getByLabel("File", { exact: true }).setInputFiles({
    name: "smoke.jsonl",
    mimeType: "application/jsonl",
    buffer: Buffer.from(SET),
  });
  await page.getByRole("button", { name: "Upload set" }).click();
  const uploaded = page.getByRole("status").filter({ hasText: "Uploaded" });
  await expect(uploaded).toContainText("Uploaded smoke with 2 questions.");
  await expect(uploaded).toContainText("gone.md");
  await uploaded.getByRole("link", { name: "smoke" }).click();

  const runs = page.getByRole("table", { name: "Runs" });
  await page.getByLabel("Retrieval mode").selectOption("sparse");
  await page.getByRole("button", { name: "Run evaluation" }).click();
  await expect(runs.getByText("Completed", { exact: true })).toHaveCount(1, { timeout: 30_000 });
  await page.getByLabel("Retrieval mode").selectOption("dense");
  await page.getByRole("button", { name: "Run evaluation" }).click();
  await expect(runs.getByText("Completed", { exact: true })).toHaveCount(2, { timeout: 30_000 });

  await runs.getByRole("link").first().click();
  await expect(page.getByRole("heading", { level: 1, name: "Run of smoke" })).toBeVisible();
  await expect(page.getByRole("table", { name: "Retrieval metrics by cut-off" })).toBeVisible();
  const questions = page.getByRole("table", { name: "Per-question results" });
  await expect(questions.getByRole("row")).toHaveCount(3);
  await questions.getByRole("button", { name: "Details for What does ETIMEDOUT mean?" }).click();
  await expect(page.getByRole("list", { name: "Ranked documents" })).toContainText("Timeouts");
  await expect(page.getByRole("link", { name: "Open in Playground" })).toHaveAttribute(
    "href",
    /\/ui\/playground\?collection=.*question=What\+does\+ETIMEDOUT\+mean%3F&kind=retrieval&mode=dense/,
  );

  await page.goBack();
  const boxes = page.getByRole("table", { name: "Runs" }).getByRole("checkbox");
  await boxes.nth(0).check();
  await boxes.nth(1).check();
  await page.getByRole("button", { name: "Compare" }).click();
  await expect(page.getByRole("heading", { level: 1, name: "Compare runs" })).toBeVisible();
  await expect(page.getByRole("table", { name: "Metric changes" })).toBeVisible();
  await expect(page.getByRole("table", { name: "Snapshot and parameter changes" })).toContainText(
    "Retrieval mode",
  );

  await request.delete(`/api/v1/collections/${name}`);
  expect(errors).toEqual([]);
});
