# Per-document access control — plan

Spec: `docs/superpowers/specs/2026-12-04-document-access-control-design.md`.

1. Model: `Document.access_groups`, `normalize_access_groups`, `can_read`, `can_write`,
   `RetrievalRequest.access_groups`.
2. Metadata stores: migration 4 (`documents.access_groups`, JSON text in SQLite, `jsonb` in
   PostgreSQL); `list_documents` and `filtered_chunk_ids` take the caller's groups;
   `set_access_groups`. Contract test against SQLite.
3. Vector stores: `access` payload list, `search(..., access_groups)` (in memory; Qdrant
   `IsEmpty` or `MatchAny`, combined with metadata filters; keyword payload index on servers).
4. Retrievers and pipeline: pass the caller's groups to both retrievers; after hydration, drop
   chunks whose document the metadata store does not show the caller.
5. Engine: payloads at ingestion and on metadata or group changes; `set_access_groups` (payloads
   first, store second, restore on failure); ownership on ingestion, delete and patch; read
   methods hide invisible documents; duplicates of hidden documents are not reported.
6. API: `api_keys[].groups`, `Principal.groups`, `require(..., whole_collection=True)` for
   collection and evaluation routes, `PUT .../access`, `access_groups` form field, groups on every
   document route.
7. CLI `--access-group`/`--public`, SDK `set_access_groups` and `upload(access_groups=...)`, web
   types and document page.
8. Tests: rules, both vector stores, both metadata stores, every retrieval mode, a stale-payload
   case, every API route with restricted and unrestricted keys, CLI, SDK operations; full suite
   on SQLite and PostgreSQL.
9. Docs: REST API (access groups section), configuration, threat model, README, SDK guide,
   CHANGELOG.
