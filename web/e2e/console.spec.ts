import { expect, test, type Page } from "@playwright/test";

/** Fail the test on any console error, including CSP violations. */
function collectErrors(page: Page): string[] {
  const errors: string[] = [];
  page.on("console", (message) => {
    if (message.type() === "error") {
      errors.push(message.text());
    }
  });
  page.on("pageerror", (error) => errors.push(error.message));
  return errors;
}

test("create a collection, ingest documents, inspect and delete them", async ({ page }) => {
  const errors = collectErrors(page);
  const name = `e2e-${Date.now()}`;
  const nav = page.getByRole("navigation", { name: "Main" });

  await page.goto("/ui/collections");
  await page.getByLabel("New collection").fill(name);
  await page.getByRole("button", { name: "Create collection" }).click();
  await expect(page.getByRole("link", { name })).toBeVisible();
  await expect(page).toHaveURL(new RegExp(`collection=${name}`));

  await nav.getByRole("link", { name: "Ingestion" }).click();
  await page.getByLabel("Choose files").setInputFiles([
    {
      name: "errors.md",
      mimeType: "text/markdown",
      buffer: Buffer.from("# Errors\n\nECONNRESET means the peer reset the TCP connection.\n"),
    },
    {
      name: "timeouts.md",
      mimeType: "text/markdown",
      buffer: Buffer.from("# Timeouts\n\nETIMEDOUT means the peer did not answer in time.\n"),
    },
  ]);
  await page.getByRole("button", { name: "Upload 2 files" }).click();
  await expect(page.getByText("Finished: 2 of 2 files")).toBeVisible({ timeout: 30_000 });
  await expect(page.getByText("Indexed (v1)")).toHaveCount(2);

  await page.getByRole("link", { name: "View documents" }).click();
  await expect(page.getByRole("heading", { name })).toBeVisible();
  await page.getByRole("link", { name: "Errors" }).click();
  await expect(page.getByText("ECONNRESET means the peer reset the TCP connection.")).toBeVisible();

  await page.getByRole("button", { name: "Delete document" }).click();
  await page.getByRole("button", { name: "Yes, delete document" }).click();
  await expect(page.getByRole("heading", { name })).toBeVisible();
  await expect(page.getByRole("link", { name: "Errors" })).toHaveCount(0);
  await expect(page.getByRole("link", { name: "Timeouts" })).toBeVisible();

  await nav.getByRole("link", { name: "Collections" }).click();
  await page.getByRole("button", { name: `Delete ${name}` }).click();
  await page.getByLabel(`Type ${name} to confirm`).fill(name);
  await page.getByRole("button", { name: "Delete collection" }).click();
  await expect(page.getByRole("link", { name })).toHaveCount(0);

  expect(errors).toEqual([]);
});

test("the system page shows models and readiness", async ({ page }) => {
  const errors = collectErrors(page);
  await page.goto("/ui/system");
  await expect(page.getByText("hashing:", { exact: false })).toBeVisible();
  await expect(page.getByText("Ready", { exact: true })).toBeVisible();
  await expect(page.getByText("fake:fake-model")).toBeVisible();
  expect(errors).toEqual([]);
});
