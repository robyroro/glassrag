# Tech debt before v0.2.0

Date: 2026-12-03. Decided without review rounds, as agreed for the v0.2.0 work. Measurements are
in the experiment log (2026-12-03 entry).

| Item | Decision |
|---|---|
| BM25 initial or foreign-write rebuild: 17.6 s, 3.7 GB peak at 99k chunks | Read the snapshot one row per term (`group_concat` of chunk IDs and tfs, split in C into NumPy arrays). `LexicalSnapshot` becomes columnar (`terms`, `offsets`, `positions`, `tfs`), with `from_postings` for tests and tools. Persisting arrays across restarts is deferred: staleness handling is not worth it while a rebuild takes seconds. |
| `get_collection` counts on every call | Already fixed on main: existence and compatibility checks use `with_counts=False`; only the collection endpoints count. No change. |
| SQLite ≈13 ms per document on ingestion | Measured 2.4 ms per document at 9M postings and 2.1 ms with 200 documents per transaction. Not adopted: the gain does not justify a commit path that mixes savepoints with the per-write BM25 delta protocol. |
| Shutdown waits for a running evaluation | Runs execute on evaluator-owned daemon threads (`LiveEvaluator.launch`). The API lifespan calls `LiveEvaluator.shutdown(timeout=10)`, which stops runs after the current question (status `interrupted`, results kept) and refuses new runs (409 `conflict`). A run stuck past the timeout is abandoned; `recover()` marks it at the next start. |
| Tests not hermetic about `RAG_ENGINE_*` | An autouse fixture in `tests/conftest.py` removes every `RAG_ENGINE_*` variable; tests that need one set it with `monkeypatch`. |

Ingestion jobs still run as Starlette background tasks and are waited for on shutdown; they are
usually short and have no partial state to keep, so they are left as they are.
