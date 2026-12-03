# Document management design (v0.2.0)

Date: 2026-12-03. Status: design decided by the assistant under the user's "do all" instruction
(no review round); implemented on branch `document-management`.

## Purpose

Today a document can be listed, read and deleted one at a time, and its metadata is fixed at
ingestion: changing a tag means re-uploading the file, and since unchanged content is skipped,
even that does not work. Operators of a collection with hundreds of documents need to find a
document, tag or retag many at once, and remove many at once.

Success means: metadata on one or many documents changes in one request, without re-parsing or
re-embedding, and filters (lexical and dense) see the new values immediately; many documents are
deleted in one request; the document list can be narrowed by title or source; and the console,
the CLI and the Python SDK offer all of it.

## Scope

1. Metadata updates for one document and for many: set keys, remove keys.
2. Bulk delete by document IDs.
3. A substring search (`q`) on the document list, over title and source key.
4. API, engine, CLI, SDK (sync and async) and console support, docs and tests.

Out of scope: changing a document's title or source key (the title is part of the contextual
header that is embedded, so it needs re-indexing), delete or update by metadata filter, a total
count on the document list, undo.

## Decisions

- **Patch shape:** `{"set": {key: value}, "remove": [key]}`. Explicit, so `null` stays a
  storable value (it already is at ingestion). A key in both lists, or both lists empty, is
  `invalid_input`. Keys follow the existing metadata key rule.
- **Reserved key:** `document_id` cannot be set: filters treat it as the document's ID, so a
  metadata key of that name could never be filtered on.
- **Any key may change**, including the parser's `extracted_*` keys: they are ordinary metadata.
- **Re-ingestion** of changed content rebuilds metadata from the ingestion request, as today;
  unchanged content keeps edited metadata (it is skipped). The guide says so.
- **Version and timestamps:** `version` counts content versions and does not change;
  `updated_at` does.
- **No lexical revision bump:** postings and chunk lengths do not change, and lexical filtering
  reads chunk metadata from SQLite directly, so the in-memory BM25 index stays valid.
- **Bulk limits:** at most 500 document IDs per request, the existing page limit. Duplicates
  are collapsed. IDs that do not exist in the collection are reported as `missing`, not an
  error, so a retried bulk request is safe.
- **Search:** case-insensitive substring over title and source key, with `%`, `_` and `\`
  escaped; results stay ordered by source key.

## Architecture

### Store (`storage/sqlite.py`)

- `update_documents_metadata(collection, updates: Mapping[str, Metadata], updated_at)
  -> list[str]` — in one transaction, for each document: write `documents.metadata` and
  `updated_at`, `chunks.user_metadata`, and the `user` field inside `chunks.metadata` (with
  `json_set`). Returns the IDs it found; others are skipped.
- `delete_documents(collection, document_ids) -> dict[str, list[str]]` — one transaction,
  returns the chunk IDs of each deleted document, bumps the revision once if any was deleted.
- `documents_by_ids(collection, ids) -> dict[str, Document]`, `chunk_ids_by_document(collection,
  ids) -> dict[str, list[str]]`, both batched under SQLite's parameter limit.
- `list_documents(..., query: str | None = None)`.

### Vector stores (`storage/vectors.py`, `core/protocols.py`)

`VectorStore` gains `set_payload(collection, ids, payload)`, which replaces the whole payload of
existing points (Qdrant `overwrite_payload`, batched by 256; the in-memory store replaces the
dict). Missing IDs are ignored. This is a protocol change for third-party stores, noted in the
CHANGELOG.

### Engine (`engine.py`)

- `update_document_metadata(collection, document_id, *, set=None, remove=None) -> Document` and
  `update_documents_metadata(collection, document_ids, *, set=None, remove=None)
  -> MetadataUpdateReport` (`updated: tuple[Document, ...]`, `missing: tuple[str, ...]`).
- Order: compute the new metadata per document, overwrite vector payloads, then write SQLite in
  one transaction. If SQLite fails, put the old payloads back (best effort, logged) and re-raise.
  If the vector store fails, nothing changed.
- An engine lock serializes a metadata update with committing a document version in the same
  process, so an update cannot pair one version's chunk IDs with the next version's rows. Two
  processes writing the same document at once (possible only with a Qdrant server) are not
  serialized; a later update or re-ingestion repairs the payloads.
- `delete_documents(collection, document_ids) -> BulkDeleteReport` (`deleted: tuple[
  DeletedDocumentInfo, ...]` with `document_id` and `chunks_removed`, `missing`). One SQLite
  transaction and one lexical write; vectors deleted afterwards (orphans are filtered at read
  time, as for single deletes).
- `list_documents(collection, limit, offset, query=None)`.
- The two report types live in `core/models.py` and are returned by the API as-is.

### API (`api/app.py`, `api/schemas.py`)

| Method and path | Body | Response |
|---|---|---|
| `GET /collections/{c}/documents?q=` | | `DocumentPage` |
| `PATCH /collections/{c}/documents/{id}` | `MetadataPatch {set, remove}` | `Document` (404 if missing) |
| `PATCH /collections/{c}/documents` | `BulkMetadataPatch {document_ids, set, remove}` | `MetadataUpdateReport` |
| `POST /collections/{c}/documents/delete` | `BulkDelete {document_ids}` | `BulkDeleteReport` |

Bulk delete is a POST to a sub-path because a DELETE with a body is poorly supported by proxies
and clients. Body schema errors are 422 `invalid_request` and patch rule errors (overlap, empty
patch, reserved or invalid key) are 400 `invalid_input`, as elsewhere in the API. Scoped API keys apply as
for every collection route.

### CLI

- `rag-engine documents list --query TEXT`
- `rag-engine documents tag DOC_ID... -c C --set key=value ... --remove key ...` (values parsed
  as JSON when they parse, else strings, like `--filter`)
- `rag-engine documents delete DOC_ID...` accepts several IDs and uses bulk delete.

### SDK

`rag.documents.list(..., query=None)`, `iter(..., query=None)`,
`update_metadata(collection, document_id, set=None, remove=None) -> Document`,
`update_metadata_many(collection, document_ids, set=None, remove=None) -> MetadataUpdateReport`,
`delete_many(collection, document_ids) -> BulkDeleteReport`; the same on `AsyncClient`.

### Console

- **Collection page:** a search box (debounced, kept in the URL as `q`, resets the page), a
  checkbox per row and a select-all-on-this-page checkbox. With a selection, a toolbar shows the
  count and two actions: *Edit metadata* (an inline form: rows of key, type, value to set, and
  keys to remove) and *Delete* (confirm, then a summary of what was deleted and what was
  missing). The selection clears when the page, search or collection changes.
- **Document page:** the metadata rows move into their own *Metadata* section with an *Edit*
  button that turns them into an editable form (change values, remove rows, add rows), saved as
  one patch of the differences.
- **Value types** in forms: text, number, true/false, null, chosen per row, so `"007"` stays text.

## Error handling

- Unknown collection: 404; scoped key without access: 403 (as today).
- Single-document patch on a missing document: 404 `document_not_found`.
- Bulk with every ID missing: 200 with everything in `missing`.
- Vector store failure: 502 `vector_store_error` (existing mapping), SQLite unchanged.

## Testing

- Store: metadata written to all three places; missing IDs skipped; bulk delete revisions;
  search escaping.
- Engine with the in-memory and embedded Qdrant stores: after an update, lexical, dense and
  hybrid filtered retrieval return the document under the new value and not the old; rollback
  restores payloads when SQLite fails; bulk delete removes postings and vectors.
- API: each route, validation errors, scoped-key 403 and cross-collection 404.
- SDK: sync and async against the real app (existing test pattern), surface test stays equal.
- CLI: tag, multi-delete, list --query.
- Console: unit tests for the selection toolbar, metadata form and value parsing, and an e2e
  test that tags two documents and deletes them.
