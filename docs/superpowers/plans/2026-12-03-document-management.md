# Document management implementation plan

**Goal:** metadata updates (one and many documents) without re-indexing, bulk delete, and a
title/source search on the document list, across store, engine, API, CLI, SDK and console.

**Spec:** `docs/superpowers/specs/2026-12-03-document-management-design.md`.

Executed inline on branch `document-management`, test first per task. A task is done when
`ruff check`, `ruff format --check`, `mypy` and `pytest -q` pass (and `npm run lint`,
`npm run typecheck`, `npm test` for console tasks). Commits use the configured identity, no
trailers, LF line endings.

## Tasks

1. **Store.** `SQLiteStore.update_documents_metadata`, `delete_documents`, `documents_by_ids`,
   `chunk_ids_by_document`, `list_documents(query=)` with LIKE escaping. Tests in
   `tests/unit/test_document_management_store.py`.
2. **Vector payloads.** `VectorStore.set_payload` in the protocol, the in-memory store and
   Qdrant (`overwrite_payload`, batched). Tests for both stores (embedded Qdrant test in
   `tests/integration/test_qdrant_embedded.py`).
3. **Engine.** `MetadataUpdateReport`, `BulkDeleteReport`, `DeletedDocumentInfo` in
   `core/models.py`; `RAGEngine.update_document_metadata`, `update_documents_metadata`,
   `delete_documents`, `list_documents(query=)`; patch validation (`set`/`remove` overlap, empty
   patch, reserved `document_id`, key pattern) raising `InvalidInputError`; payload rollback on
   SQLite failure. Tests: filtered lexical, dense and hybrid retrieval see new values; rollback;
   bulk delete.
4. **API.** `MetadataPatch`, `BulkMetadataPatch`, `BulkDelete` schemas; the three routes and
   `q` on the list. Tests in `tests/integration/test_document_management_api.py`, including
   scoped-key 403 and cross-collection 404 for each route.
5. **CLI.** `documents list --query`, `documents tag`, multi-ID `documents delete`. Tests in
   `tests/integration/test_cli.py`.
6. **SDK.** operations, sync and async methods, `client.models` exports. Tests in
   `tests/integration/test_sdk.py` and the operations unit test.
7. **Console: API layer.** types, `useDocuments(name, offset, q)`, `usePatchDocument`,
   `usePatchDocuments`, `useDeleteDocuments`; `lib/metadataValues.ts` (typed value rows to JSON
   and back, diffing old and new metadata into a patch). Unit tests.
8. **Console: collection page.** search box (URL `q`, debounced), selection checkboxes, toolbar
   with bulk metadata form and bulk delete with result summary. Tests.
9. **Console: document page.** Metadata section with an editor. Tests.
10. **E2E.** Playwright test: search, tag two documents, filter-retrieve in the playground is
    not needed; check the metadata shows on the document page, then bulk delete.
11. **Docs.** REST reference, SDK guide, README feature table, CHANGELOG, ROADMAP item.
