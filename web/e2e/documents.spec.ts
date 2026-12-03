import { expect, test } from "@playwright/test";
import { collectErrors } from "./helpers";

test("search, tag and bulk-delete documents", async ({ page, request }) => {
  const errors = collectErrors(page);
  const name = `e2e-docs-${Date.now()}`;
  expect((await request.post("/api/v1/collections", { data: { name } })).ok()).toBe(true);
  const upload = await request.post("/api/v1/ingestion?wait=true", {
    multipart: {
      collection: name,
      files: {
        name: "alpha.md",
        mimeType: "text/markdown",
        buffer: Buffer.from("# Alpha\n\nAlpha rotates keys.\n"),
      },
    },
  });
  expect(upload.ok()).toBe(true);
  for (const title of ["Beta", "Gamma"]) {
    const response = await request.post("/api/v1/ingestion?wait=true", {
      multipart: {
        collection: name,
        files: {
          name: `${title.toLowerCase()}.md`,
          mimeType: "text/markdown",
          buffer: Buffer.from(`# ${title}\n\n${title} backs up data.\n`),
        },
      },
    });
    expect(response.ok()).toBe(true);
  }

  await page.goto(`/ui/collections/${name}?collection=${name}`);
  await expect(page.getByRole("link", { name: "Alpha" })).toBeVisible();

  await page.getByRole("searchbox", { name: "Search documents" }).fill("gam");
  await expect(page.getByRole("link", { name: "Alpha" })).toHaveCount(0);
  await expect(page.getByRole("link", { name: "Gamma" })).toBeVisible();
  await page.getByRole("searchbox", { name: "Search documents" }).fill("");
  await expect(page.getByRole("link", { name: "Alpha" })).toBeVisible();

  await page.getByRole("checkbox", { name: "Select Beta" }).check();
  await page.getByRole("checkbox", { name: "Select Gamma" }).check();
  await page.getByRole("button", { name: "Edit metadata" }).click();
  await page.getByRole("textbox", { name: "Key of field 1" }).fill("team");
  await page.getByRole("textbox", { name: "Value of team" }).fill("storage");
  await page.getByRole("button", { name: "Apply to 2 documents" }).click();
  await expect(page.getByRole("status")).toHaveText("Updated metadata on 2 documents.");

  await page.getByRole("link", { name: "Gamma" }).click();
  const metadata = page.getByRole("table", { name: "Metadata" });
  await expect(metadata.getByRole("row", { name: "team storage" })).toBeVisible();
  await page.getByRole("button", { name: "Edit metadata" }).click();
  await page.getByRole("button", { name: "Remove team" }).click();
  await page.getByRole("button", { name: "Save metadata" }).click();
  await expect(metadata.getByRole("row", { name: "team storage" })).toHaveCount(0);
  await expect(metadata.getByRole("row", { name: "extracted_encoding utf-8" })).toBeVisible();
  await page.goBack();

  const filtered = await request.post("/api/v1/retrieval", {
    data: { query: "backs up data", collection: name, filters: { team: "storage" } },
  });
  const hits = (await filtered.json()).hits as Array<{
    chunk: { metadata: { document_title: string } };
  }>;
  expect(hits.map((h) => h.chunk.metadata.document_title)).toEqual(["Beta"]);

  await page.getByRole("checkbox", { name: "Select all documents on this page" }).check();
  await page.getByRole("button", { name: "Delete" }).click();
  await page.getByRole("button", { name: "Yes, delete 3 documents" }).click();
  await expect(page.getByRole("status")).toContainText("Deleted 3 documents");
  await expect(page.getByRole("region", { name: `Upload documents to ${name}` })).toBeVisible();

  expect((await request.delete(`/api/v1/collections/${name}`)).status()).toBe(204);
  expect(errors).toEqual([]);
});
