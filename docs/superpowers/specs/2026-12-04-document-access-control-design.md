# Per-document access control — design

Date: 2026-12-04. Status: decided (v0.4.0 item). Roadmap line: "Per-document access control".

## Question

API keys can be limited to collections, and within a collection every key sees every document.
The threat model lists per-document access control as not implemented. With the PostgreSQL store,
several processes can serve one shared corpus to many users, and teams sharing a collection need
some documents to stay within a group. What is the smallest model that is enforced everywhere a
document's text or existence can leak?

## Model

- A document has `access_groups`: a sorted set of group names (`^[A-Za-z0-9][A-Za-z0-9_.:@-]{0,127}$`,
  at most 32). An empty set means the document is visible to every key of the collection, which
  is what every existing document is.
- An API key has `groups` (`[api.api_keys] groups = [...]`). Unset (the default) means the key is
  not restricted within its collections, as today. A key with groups is *restricted*: it sees the
  documents with no groups and the documents sharing at least one group with it.
- A restricted key may change only documents it *owns*: documents whose groups are a non-empty
  subset of its groups. Documents it ingests get groups that are a non-empty subset of its groups;
  without an explicit choice they get all of the key's groups.
- The library and CLI act as unrestricted callers; access applies through the `access_groups`
  argument the API passes.

Groups are labels managed by the operator in the configuration; there are no users, roles or
group hierarchies. Collection-level scoping still applies first.

## Enforcement

The document's groups are stored once per document (`documents.access_groups`, a JSON array; one
migration in SQLite and in PostgreSQL) and copied into the vector payload of its chunks
(`access`, a list). A payload without the key is visible to everyone, so existing vectors need
no rewrite.

Retrieval takes `access_groups` (a frozen set, or `None` for unrestricted) and applies it inside
each retriever, before ranking, so that hits, scores, traces, contexts and answers can only
contain visible chunks:

- dense: a vector store filter: no `access` value, or any of the caller's groups (Qdrant: an
  `IsEmpty` condition or `MatchAny`, nested with the metadata filters; in memory: the same test);
- sparse: the allowed chunk IDs from the metadata store, which joins chunks to documents whose
  groups are empty or intersect the caller's (`json_each` in SQLite, `?|` over `jsonb` in
  PostgreSQL), the same path metadata filters take.

Fusion, reranking and adaptive depth only see what the retrievers return.

API routes, for a restricted key:

| Route | Behaviour |
|---|---|
| retrieval, query (also streamed) | Only visible documents are retrieved |
| list documents | Only visible documents, filtered in SQL so pages stay full |
| get document, list chunks | 404 when not visible (same as missing) |
| delete, metadata patch, bulk forms | Only owned documents; others are reported missing (404 for single ones) |
| set access groups | Owned documents only, new groups a non-empty subset of the key's |
| ingestion | Groups a non-empty subset of the key's (default: all of them); a file whose source key belongs to a document the key does not own is rejected instead of replacing it |
| create or delete a collection | 403: it affects documents of other groups |
| evaluation routes | 403: runs and their results span the whole collection |
| ingestion job status | Unchanged: job IDs are random 128-bit values returned only to the uploader |

The metadata key `access` is not reserved: groups live in a separate field, and the vector
payload keeps user metadata under `user`.

## Interfaces

- `Document.access_groups` in the API, SDK and web console types; the document page shows the
  groups.
- `POST /ingestion` form field `access_groups` (JSON list); `PUT
  /collections/{name}/documents/{id}/access` with `{"access_groups": [...]}`.
- Python: `ingest_bytes`, `ingest_path` and `IngestionSource` accept `access_groups` (the
  document's; `None` keeps a replaced document's groups); `RAGEngine.set_access_groups(collection,
  document_ids, groups)`; `retrieve`, `query`, `stream_query`, `list_documents`, `get_document`
  and `list_chunks` accept `access_groups` (the caller's); write methods take the caller's groups
  as `caller_groups`.
- CLI: `rag-engine ingest --access-group NAME` (repeatable) or `--public`.

## Out of scope

- Identity providers, per-user tokens, group hierarchies and deny rules.
- Access to vectors or the metadata store outside the engine (an operator concern).
- Hiding collection-level counts (`chunk_count`, `document_count` in collection info) from
  restricted keys.

## Acceptance

- Unit tests for the visibility and ownership rules, both vector stores, both metadata stores
  (the contract tests compare them), and the pipeline in every retrieval mode: a restricted
  caller never receives a chunk of a document outside its groups.
- API tests for every route in the table, with a restricted and an unrestricted key.
- Configuration, API, threat model and README updated.
