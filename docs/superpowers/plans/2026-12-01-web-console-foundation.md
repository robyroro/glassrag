# Web Console Foundation Implementation Plan (plan 1 of 2)

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Ship everything the web console's screens will stand on: the backend changes, the `/ui` mount, packaging into the wheel and the Docker image, the React app skeleton with design tokens, the API client, the SSE parser, the excerpt highlighter and a navigable app shell, all covered by tests and CI.

**Architecture:** A Vite + React + TypeScript single-page app lives in `web/` and builds into `src/rag_engine/api/ui_static/`, which FastAPI serves at `/ui` with a strict CSP. The app talks only to the public REST API under `/api/v1` on the same origin. Plan 2 (written after this plan lands) builds the Collections, Documents, Ingestion, Playground and System screens and the Playwright end-to-end test on top of this foundation.

**Tech Stack:** Python 3.12, FastAPI, pytest, hatchling; Node 22, React 19, React Router 8, TanStack Query 5, Vite 8, TypeScript 6.0, Vitest 5, Testing Library, axe-core, ESLint 10.

**Spec:** `docs/superpowers/specs/2026-12-01-web-console-design.md`

---

## Conventions for every task

- Prerequisites: `uv` and Node.js 22+ on `PATH`. Run Python commands from the repository root and npm commands from `web/` unless a step says otherwise.
- Write files with LF line endings (the repository enforces `* text=auto eol=lf`).
- Commits use the configured git identity, a short imperative subject and no co-author or tool trailers.
- After each Python change run `uv run ruff check src tests scripts && uv run ruff format --check src tests scripts && uv run mypy`; after each web change run `npm run lint && npm run typecheck && npm test`. A task is done only when these pass.
- Package versions below were current on 2026-12-01. If a library's API differs from the code shown (for example an import path moved in React Router 8), follow that library's current documentation, keep the behaviour the tests describe, and note the deviation in the commit message.

## File structure

Backend (Python):

| File | Responsibility |
|---|---|
| `src/rag_engine/storage/sqlite.py` (modify) | `get_collection(name, *, with_counts=True)` |
| `src/rag_engine/engine.py` (modify) | `require_collection()`; existence checks without counts |
| `src/rag_engine/api/app.py` (modify) | use `require_collection`; `Cache-Control` default; mount the UI; `ui_dir` parameter |
| `src/rag_engine/api/ui.py` (create) | serve the built console under `/ui` with CSP and cache headers |
| `src/rag_engine/config.py` (modify) | `ApiSettings.ui_enabled` |
| `scripts/check_wheel_ui.py` (create) | fail a build whose wheel lacks the console |
| `tests/unit/test_storage_query_plans.py` (modify) | no counting on internal paths |
| `tests/integration/test_api.py` (modify) | ingestion into a missing collection |
| `tests/integration/test_ui.py` (create) | `/ui` behaviour |
| `tests/unit/test_check_wheel_ui.py` (create) | wheel check script |

Web (`web/`):

| File | Responsibility |
|---|---|
| `package.json`, `package-lock.json`, `tsconfig.json`, `vite.config.ts`, `eslint.config.js`, `index.html` | toolchain |
| `src/main.tsx` | entry: fonts, CSS, theme, render |
| `src/App.tsx` | providers and router |
| `src/routes.tsx` | route table shared by the app and tests |
| `src/styles/tokens.css` | design tokens (single source, `light-dark()` values) |
| `src/styles/base.css` | element defaults, focus ring, reduced motion |
| `src/lib/contrast.ts` | WCAG luminance, contrast ratio, token parser |
| `src/lib/apiKey.ts` | API key in `sessionStorage` |
| `src/lib/theme.ts` | theme preference in `localStorage`, `data-theme` attribute |
| `src/lib/highlight.ts` | locate a citation excerpt inside chunk text |
| `src/api/errors.ts` | `ApiError` from the API error envelope |
| `src/api/client.ts` | `apiFetch`, `apiJson`, headers, request IDs |
| `src/api/types.ts` | TypeScript mirrors of the API models used so far |
| `src/api/sse.ts` | incremental SSE parser and stream reader |
| `src/api/queryClient.ts` | TanStack Query client with retry and auth reporting |
| `src/auth/authRequired.ts` | publish/subscribe for "the server wants a key" |
| `src/components/AppShell.tsx` | top bar, navigation, collection selector, theme toggle, key prompt, outlet |
| `src/components/CollectionSelect.tsx` | active collection kept in `?collection=` |
| `src/components/ApiKeyPrompt.tsx` | inline API key form |
| `src/components/ThemeToggle.tsx` | system / light / dark |
| `src/hooks/useCollectionParam.ts` | read and write `?collection=` |
| `src/pages/*.tsx` | placeholder screens replaced in plan 2 |
| `src/test/setup.ts`, `src/test/render.tsx`, `src/test/axe.ts`, `src/test/fetch.ts` | test helpers |

CI and deployment: `.github/workflows/ci.yml`, `.github/workflows/security.yml`, `.github/dependabot.yml`, `Dockerfile`, `.dockerignore`, `.gitignore`, `pyproject.toml`, `scripts/compose_smoke.sh`.

---

### Task 1: Check collection existence without counting rows

`get_collection()` runs two `COUNT(*)` subqueries. The ingestion and query endpoints, document reads and writes, and the compatibility check call it only to confirm the collection exists or to read its embedding model. This task adds a counting-free path.

**Files:**
- Modify: `src/rag_engine/storage/sqlite.py:212-224`
- Modify: `src/rag_engine/engine.py:31-37,280-312,653-672`
- Modify: `src/rag_engine/api/app.py:421,518`
- Test: `tests/unit/test_storage_query_plans.py`, `tests/integration/test_api.py`

- [ ] **Step 1: Write the failing tests**

Append to `tests/unit/test_storage_query_plans.py`:

```python
from rag_engine.core.errors import CollectionNotFoundError

# The per-collection chunk count in get_collection(); internal paths must not run it.
COUNTING = "FROM chunks k WHERE k.collection"


def traced_statements(conn: sqlite3.Connection, action: Callable[[], object]) -> list[str]:
    statements: list[str] = []
    conn.set_trace_callback(statements.append)
    try:
        action()
    finally:
        conn.set_trace_callback(None)
    return statements


def assert_not_counted(statements: list[str]) -> None:
    assert statements, "no statements were traced"
    counted = [sql for sql in statements if COUNTING in sql]
    assert not counted, f"collection rows were counted: {counted}"


def test_retrieval_does_not_count_the_collection(engine: RAGEngine) -> None:
    statements = traced_statements(engine.store._conn, lambda: engine.retrieve("topic 3", "docs"))
    assert_not_counted(statements)


def test_ingestion_does_not_count_the_collection(engine: RAGEngine) -> None:
    statements = traced_statements(
        engine.store._conn,
        lambda: engine.ingest_sources("docs", [source("doc9", "a new document about topic 9")]),
    )
    assert_not_counted(statements)


def test_document_reads_and_deletes_do_not_count_the_collection(engine: RAGEngine) -> None:
    document_id = engine.store.list_documents("docs")[0].id
    statements = traced_statements(
        engine.store._conn,
        lambda: (
            engine.list_documents("docs"),
            engine.get_document("docs", document_id),
            engine.list_chunks("docs", document_id),
            engine.delete_document("docs", document_id),
        ),
    )
    assert_not_counted(statements)


def test_get_collection_counts_only_when_asked(engine: RAGEngine) -> None:
    counted = engine.store.get_collection("docs")
    assert (counted.document_count, counted.chunk_count >= 5) == (5, True)
    bare = engine.store.get_collection("docs", with_counts=False)
    assert (bare.document_count, bare.chunk_count) == (0, 0)
    assert bare.dimension == counted.dimension == 256


def test_require_collection(engine: RAGEngine) -> None:
    engine.require_collection("docs")
    with pytest.raises(CollectionNotFoundError):
        engine.require_collection("missing")
```

Append to `tests/integration/test_api.py`:

```python
def test_ingestion_into_a_missing_collection_is_404(client: TestClient) -> None:
    response = client.post(
        "/api/v1/ingestion?wait=true",
        data={"collection": "missing"},
        files=[("files", ("errors.md", DOC, "text/markdown"))],
    )
    assert response.status_code == 404
    assert response.json()["error"]["code"] == "collection_not_found"
```

- [ ] **Step 2: Run the tests to verify they fail**

Run: `uv run pytest tests/unit/test_storage_query_plans.py tests/integration/test_api.py -q`
Expected: FAIL. `test_retrieval_does_not_count_the_collection`, `test_ingestion_does_not_count_the_collection` and `test_document_reads_and_deletes_do_not_count_the_collection` fail with "collection rows were counted"; `test_get_collection_counts_only_when_asked` fails with `TypeError: ... unexpected keyword argument 'with_counts'`; `test_require_collection` fails with `AttributeError`. The new API test passes already (it guards the behaviour while the endpoint changes).

- [ ] **Step 3: Add `with_counts` to the store**

Replace `get_collection` in `src/rag_engine/storage/sqlite.py`:

```python
    def get_collection(self, name: str, *, with_counts: bool = True) -> CollectionInfo:
        """Return a collection's configuration and, by default, its document and chunk counts.

        Counting reads every row of the collection. Callers that need only the configuration
        pass ``with_counts=False`` and get zero counts.
        """
        if with_counts:
            sql = """
                SELECT c.*,
                       (SELECT COUNT(*) FROM documents d WHERE d.collection = c.name)
                           AS document_count,
                       (SELECT COUNT(*) FROM chunks k WHERE k.collection = c.name) AS chunk_count
                FROM collections c WHERE c.name = ?
                """
        else:
            sql = """
                SELECT c.*, 0 AS document_count, 0 AS chunk_count
                FROM collections c WHERE c.name = ?
                """
        rows = self._query(sql, (name,))
        if not rows:
            raise CollectionNotFoundError(name)
        return self._collection(rows[0])
```

The tests detect counting by the text of the chunk subquery (`FROM chunks k WHERE k.collection`), which only the counting branch contains.

- [ ] **Step 4: Add `require_collection` and use it in the engine**

In `src/rag_engine/engine.py`, add `CollectionNotFoundError` to the `rag_engine.core.errors` import:

```python
from rag_engine.core.errors import (
    CollectionNotFoundError,
    ConfigurationError,
    ConflictError,
    InvalidInputError,
    ProviderError,
    RagEngineError,
)
```

Add after `get_collection`:

```python
    def require_collection(self, name: str) -> None:
        """Raise ``CollectionNotFoundError`` unless the collection exists. Counts nothing."""
        if not self.store.collection_exists(self._name(name)):
            raise CollectionNotFoundError(name)
```

Replace the existence-only calls:

```python
    def delete_collection(self, name: str) -> None:
        """Delete a collection, its documents, chunks, lexical postings and vectors."""
        self.require_collection(name)
        self.store.delete_collection(name)
        self.sparse.evict(name)
        self.vectors.drop_collection(name)

    def _compatible_collection(self, name: str) -> CollectionInfo:
        info = self.store.get_collection(self._name(name), with_counts=False)
        if info.embedding_model != self.embedder.model or info.dimension != self.embedder.dimension:
            raise ConfigurationError(
                f"collection '{name}' was indexed with "
                f"{info.embedding_provider}:{info.embedding_model} "
                f"({info.dimension} dimensions) but the engine is configured with "
                f"{self.embedder.provider}:{self.embedder.model} ({self.embedder.dimension}). "
                "Use the original embedding model or re-index into a new collection."
            )
        return info
```

In `verify_collection`, `list_documents`, `get_document` and `delete_document`, replace `self.get_collection(...)` with `self.require_collection(...)`, keeping the same argument:

```python
    def verify_collection(self, name: str) -> dict[str, Any]:
        """Compare chunk rows with stored vectors. A mismatch indicates an interrupted write."""
        self.require_collection(name)
        ...

    def list_documents(self, collection: str, limit: int = 100, offset: int = 0) -> list[Document]:
        self.require_collection(collection)
        return self.store.list_documents(collection, limit, offset)

    def get_document(self, collection: str, document_id: str) -> Document:
        self.require_collection(collection)
        return self.store.get_document(collection, document_id)

    def delete_document(self, collection: str, document_id: str) -> int:
        """Delete a document with its chunks, postings and vectors; return the chunk count."""
        self.require_collection(collection)
        ...
```

(`...` marks unchanged lines that follow the edited line; do not type it.)

- [ ] **Step 5: Use it in the API**

In `src/rag_engine/api/app.py`, in `ingest` replace `rag.get_collection(collection)` with `rag.require_collection(collection)`, and in `query` (streaming branch) replace `rag.get_collection(body.collection)` with `rag.require_collection(body.collection)`.

- [ ] **Step 6: Run the tests to verify they pass**

Run: `uv run pytest -q`
Expected: all tests pass (the earlier count plus 6 new), 4 skipped.

- [ ] **Step 7: Lint, type check, commit**

```bash
uv run ruff check src tests scripts && uv run ruff format --check src tests scripts && uv run mypy
git add src/rag_engine/storage/sqlite.py src/rag_engine/engine.py src/rag_engine/api/app.py tests/unit/test_storage_query_plans.py tests/integration/test_api.py
git commit -m "Check collection existence without counting its rows"
```

---

### Task 2: Measure the lookup cost

**Files:** none committed except `CHANGELOG.md` in Task 14 (record the numbers there).

- [ ] **Step 1: Run the measurement**

Run from the repository root:

```bash
uv run python - <<'EOF'
import tempfile
import timeit
from pathlib import Path

from rag_engine import RAGEngine
from rag_engine.config import Settings
from rag_engine.embeddings.providers import HashingEmbedder
from rag_engine.storage.sqlite import SQLiteStore
from rag_engine.storage.vectors import InMemoryVectorStore

N = 99_000
with tempfile.TemporaryDirectory() as tmp:
    settings = Settings(
        data_dir=Path(tmp),
        embedding={"provider": "hashing", "dimension": 64},
        vector_store={"provider": "memory"},
    )
    rag = RAGEngine(
        settings,
        store=SQLiteStore(Path(tmp) / "meta.sqlite3"),
        vectors=InMemoryVectorStore(),
        embedder=HashingEmbedder(64),
    )
    rag.create_collection("bench")
    conn = rag.store._conn
    conn.execute(
        "INSERT INTO documents VALUES "
        "('d1','bench','k','t',NULL,'text/plain','f',1,0,?,'{}','2026-01-01','2026-01-01')",
        (N,),
    )
    conn.executemany(
        "INSERT INTO chunks VALUES (?, 'bench', 'd1', ?, 'x', 1, '{}', '{}')",
        ((f"c{i}", i) for i in range(N)),
    )
    conn.commit()
    calls = {
        "get_collection, counts": lambda: rag.store.get_collection("bench"),
        "get_collection, no counts": lambda: rag.store.get_collection("bench", with_counts=False),
        "require_collection": lambda: rag.require_collection("bench"),
    }
    for label, call in calls.items():
        runs = 200
        best = min(timeit.repeat(call, number=runs, repeat=5)) / runs * 1000
        print(f"{label:28} {best:.3f} ms")
    rag.close()
EOF
```

Expected: three lines. `get_collection, counts` is the old cost of every ingestion and query request (milliseconds at 99k chunks); the other two are well under 0.1 ms.

- [ ] **Step 2: Keep the output**

Copy the three lines into the Task 14 CHANGELOG entry. Nothing to commit now.

---

### Task 3: Serve the built console at `/ui`

**Files:**
- Create: `src/rag_engine/api/ui.py`
- Modify: `src/rag_engine/config.py:204-212`, `src/rag_engine/api/app.py` (signature of `create_app`, middleware, end of `create_app`)
- Test: `tests/integration/test_ui.py`

- [ ] **Step 1: Write the failing tests**

Create `tests/integration/test_ui.py`:

```python
"""The web console mount: SPA fallback, security and cache headers, and the enable switch."""

from __future__ import annotations

import logging
from collections.abc import Iterator
from pathlib import Path

import pytest

pytest.importorskip("fastapi")

from fastapi.testclient import TestClient

from helpers import make_engine
from rag_engine.api.app import create_app
from rag_engine.api.security import hash_key
from rag_engine.config import ApiSettings

INDEX = '<!doctype html><title>console</title><div id="root"></div>'


def make_static(tmp_path: Path) -> Path:
    static = tmp_path / "ui_static"
    (static / "assets").mkdir(parents=True)
    (static / "index.html").write_text(INDEX, encoding="utf-8", newline="\n")
    (static / "assets" / "index-abc123.js").write_text("export {};", encoding="utf-8")
    (static / "assets" / "index-abc123.css").write_text("body{}", encoding="utf-8")
    (static / "assets" / "plex-abc123.woff2").write_bytes(b"wOF2")
    return static


def ui_client(tmp_path: Path, static: Path | None, **api: object) -> Iterator[TestClient]:
    rag = make_engine(tmp_path)
    api_settings = ApiSettings.model_validate({**rag.settings.api.model_dump(), **api})
    settings = rag.settings.model_copy(update={"api": api_settings})
    app = create_app(settings, engine=rag, ui_dir=static)
    with TestClient(app) as client:
        yield client
    rag.close()


@pytest.fixture
def client(tmp_path: Path) -> Iterator[TestClient]:
    yield from ui_client(tmp_path, make_static(tmp_path))


def test_index_is_served_with_security_headers(client: TestClient) -> None:
    response = client.get("/ui/")
    assert response.status_code == 200
    assert response.headers["content-type"].startswith("text/html")
    assert response.text == INDEX
    csp = response.headers["content-security-policy"]
    assert "default-src 'self'" in csp
    assert "script-src 'self'" in csp
    assert "frame-ancestors 'none'" in csp
    assert response.headers["cache-control"] == "no-cache"
    assert response.headers["referrer-policy"] == "no-referrer"


def test_ui_without_slash_redirects(client: TestClient) -> None:
    response = client.get("/ui", follow_redirects=False)
    assert response.status_code == 307
    assert response.headers["location"] == "/ui/"


def test_deep_links_return_the_index(client: TestClient) -> None:
    response = client.get("/ui/collections/docs/documents/abc")
    assert response.status_code == 200
    assert response.text == INDEX


def test_assets_are_cached_and_typed(client: TestClient) -> None:
    script = client.get("/ui/assets/index-abc123.js")
    assert script.status_code == 200
    assert script.headers["content-type"].startswith("text/javascript")
    assert script.headers["cache-control"] == "public, max-age=31536000, immutable"
    style = client.get("/ui/assets/index-abc123.css")
    assert style.headers["content-type"].startswith("text/css")
    font = client.get("/ui/assets/plex-abc123.woff2")
    assert font.headers["content-type"] == "font/woff2"


def test_missing_asset_is_404(client: TestClient) -> None:
    response = client.get("/ui/assets/missing.js")
    assert response.status_code == 404
    assert response.json()["error"]["code"] == "not_found"


def test_paths_cannot_escape_the_static_directory(client: TestClient, tmp_path: Path) -> None:
    (tmp_path / "secret.txt").write_text("top secret", encoding="utf-8")
    response = client.get("/ui/..%2fsecret.txt")
    assert "top secret" not in response.text
    response = client.get("/ui/%2e%2e/secret.txt")
    assert "top secret" not in response.text


def test_api_responses_still_forbid_caching(client: TestClient) -> None:
    assert client.get("/api/v1/health").headers["cache-control"] == "no-store"


def test_console_loads_without_a_key_but_the_api_requires_one(tmp_path: Path) -> None:
    keys = [{"name": "ops", "sha256": hash_key("secret-key")}]
    for client in ui_client(tmp_path, make_static(tmp_path), api_keys=keys):
        assert client.get("/ui/").status_code == 200
        assert client.get("/api/v1/collections").status_code == 401


def test_disabled_console_is_not_mounted(tmp_path: Path) -> None:
    for client in ui_client(tmp_path, make_static(tmp_path), ui_enabled=False):
        assert client.get("/ui/").status_code == 404


def test_missing_build_is_not_mounted_and_logged(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    caplog.set_level(logging.INFO, logger="rag_engine.api.ui")
    for client in ui_client(tmp_path, tmp_path / "no-build"):
        assert client.get("/ui/").status_code == 404
    assert "web console is not available" in caplog.text
```

- [ ] **Step 2: Run the tests to verify they fail**

Run: `uv run pytest tests/integration/test_ui.py -q`
Expected: FAIL with `TypeError: create_app() got an unexpected keyword argument 'ui_dir'`.

- [ ] **Step 3: Add the setting**

In `src/rag_engine/config.py`, add to `ApiSettings` after `max_upload_files`:

```python
    ui_enabled: bool = Field(
        default=True,
        description="Serve the web console at /ui when its built files are installed.",
    )
```

- [ ] **Step 4: Create the mount module**

Create `src/rag_engine/api/ui.py`:

```python
"""Serve the built web console under ``/ui``.

The console is a single-page application built by ``npm --prefix web run build`` into the
``ui_static`` directory next to this module. Unknown paths under ``/ui/`` return ``index.html``
so client-side routes can be bookmarked. The pages load without an API key; the console then
calls the REST API with the key the user enters, and the API enforces it.
"""

from __future__ import annotations

import logging
from pathlib import Path

from fastapi import FastAPI
from fastapi.responses import FileResponse, RedirectResponse

from rag_engine.core.errors import NotFoundError

logger = logging.getLogger(__name__)

UI_PREFIX = "/ui"
DEFAULT_UI_DIR = Path(__file__).with_name("ui_static")
CONTENT_SECURITY_POLICY = "; ".join(
    [
        "default-src 'self'",
        "script-src 'self'",
        "style-src 'self'",
        "img-src 'self' data:",
        "connect-src 'self'",
        "frame-ancestors 'none'",
        "base-uri 'none'",
        "form-action 'self'",
    ]
)
IMMUTABLE = "public, max-age=31536000, immutable"
# Explicit types: the Windows registry can map .js to text/plain, which browsers refuse to run
# under X-Content-Type-Options: nosniff.
MEDIA_TYPES = {
    ".html": "text/html; charset=utf-8",
    ".js": "text/javascript; charset=utf-8",
    ".css": "text/css; charset=utf-8",
    ".svg": "image/svg+xml",
    ".woff2": "font/woff2",
    ".woff": "font/woff",
    ".json": "application/json",
    ".png": "image/png",
    ".ico": "image/x-icon",
}


def _file(path: Path, cache_control: str) -> FileResponse:
    return FileResponse(
        path,
        media_type=MEDIA_TYPES.get(path.suffix.lower(), "application/octet-stream"),
        headers={
            "Cache-Control": cache_control,
            "Content-Security-Policy": CONTENT_SECURITY_POLICY,
            "Referrer-Policy": "no-referrer",
        },
    )


def mount_ui(app: FastAPI, static_dir: Path, *, enabled: bool) -> bool:
    """Add the console routes to ``app``. Returns whether the console was mounted."""
    index = static_dir / "index.html"
    if not enabled:
        logger.info("web console is disabled (api.ui_enabled = false)")
        return False
    if not index.is_file():
        logger.info(
            "web console is not available: %s is missing; build it with "
            "'npm --prefix web ci && npm --prefix web run build'",
            index,
        )
        return False
    root = static_dir.resolve()

    @app.get(UI_PREFIX, include_in_schema=False)
    def ui_root() -> RedirectResponse:
        return RedirectResponse(f"{UI_PREFIX}/", status_code=307)

    @app.get(f"{UI_PREFIX}/{{path:path}}", include_in_schema=False)
    def ui_file(path: str) -> FileResponse:
        candidate = (root / path).resolve()
        if path and candidate.is_relative_to(root) and candidate.is_file():
            cache = IMMUTABLE if candidate.parent == root / "assets" else "no-cache"
            return _file(candidate, cache)
        if path.startswith("assets/"):
            raise NotFoundError("asset not found")
        return _file(index, "no-cache")

    return True
```

- [ ] **Step 5: Wire it into the app**

In `src/rag_engine/api/app.py`:

1. Add imports: `from pathlib import Path, PurePath` (replace the existing `from pathlib import PurePath`) and `from rag_engine.api.ui import DEFAULT_UI_DIR, mount_ui`.
2. Change the signature:

```python
def create_app(
    settings: Settings | None = None,
    *,
    engine: RAGEngine | None = None,
    ui_dir: Path | None = None,
) -> FastAPI:
```

3. In `request_context`, replace `response.headers["Cache-Control"] = "no-store"` with:

```python
        # The console sets its own caching for static files; everything else is never cached.
        response.headers.setdefault("Cache-Control", "no-store")
```

4. Just before `app.state.engine = rag` at the end of `create_app`, add:

```python
    mount_ui(app, ui_dir or DEFAULT_UI_DIR, enabled=api.ui_enabled)
```

- [ ] **Step 6: Run the tests to verify they pass**

Run: `uv run pytest tests/integration/test_ui.py -q`
Expected: 10 passed.

Run: `uv run pytest -q`
Expected: everything passes.

- [ ] **Step 7: Lint, type check, commit**

```bash
uv run ruff check src tests scripts && uv run ruff format --check src tests scripts && uv run mypy
git add src/rag_engine/api/ui.py src/rag_engine/api/app.py src/rag_engine/config.py tests/integration/test_ui.py
git commit -m "Serve the web console at /ui when it is built"
```

---

### Task 4: Package the console into the wheel

**Files:**
- Modify: `.gitignore`, `pyproject.toml`
- Create: `scripts/check_wheel_ui.py`
- Test: `tests/unit/test_check_wheel_ui.py`

- [ ] **Step 1: Write the failing test**

Create `tests/unit/test_check_wheel_ui.py`:

```python
"""scripts/check_wheel_ui.py rejects wheels built without the web console."""

from __future__ import annotations

import importlib.util
import zipfile
from pathlib import Path
from types import ModuleType

from helpers import REPO_ROOT

SCRIPT = REPO_ROOT / "scripts" / "check_wheel_ui.py"


def load_script() -> ModuleType:
    spec = importlib.util.spec_from_file_location("check_wheel_ui", SCRIPT)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def make_wheel(path: Path, names: list[str]) -> Path:
    with zipfile.ZipFile(path, "w") as archive:
        for name in names:
            archive.writestr(name, "x")
    return path


def test_a_complete_wheel_passes(tmp_path: Path) -> None:
    check = load_script()
    wheel = make_wheel(
        tmp_path / "ok.whl",
        [
            "rag_engine/__init__.py",
            "rag_engine/api/ui_static/index.html",
            "rag_engine/api/ui_static/assets/index-abc.js",
        ],
    )
    assert check.missing_ui(wheel) == []
    assert check.main([str(wheel)]) == 0


def test_a_wheel_without_the_console_fails(tmp_path: Path) -> None:
    check = load_script()
    wheel = make_wheel(tmp_path / "bad.whl", ["rag_engine/__init__.py"])
    problems = check.missing_ui(wheel)
    assert len(problems) == 2
    assert check.main([str(wheel)]) == 1


def test_no_arguments_is_a_usage_error() -> None:
    assert load_script().main([]) == 2
```

- [ ] **Step 2: Run it to verify it fails**

Run: `uv run pytest tests/unit/test_check_wheel_ui.py -q`
Expected: FAIL with `FileNotFoundError` for `scripts/check_wheel_ui.py`.

- [ ] **Step 3: Create the script**

Create `scripts/check_wheel_ui.py`:

```python
"""Fail when a built wheel does not contain the web console.

    uv build --wheel && python scripts/check_wheel_ui.py dist/*.whl

The console's files are git-ignored build output that Hatch includes through its ``artifacts``
setting. A wheel built before ``npm --prefix web run build`` silently has no console; release
builds run this check so that cannot ship.
"""

from __future__ import annotations

import sys
import zipfile
from pathlib import Path

INDEX = "rag_engine/api/ui_static/index.html"
ASSETS = "rag_engine/api/ui_static/assets/"


def missing_ui(wheel: Path) -> list[str]:
    with zipfile.ZipFile(wheel) as archive:
        names = archive.namelist()
    problems: list[str] = []
    if INDEX not in names:
        problems.append(f"{INDEX} is missing")
    if not any(name.startswith(ASSETS) and name.endswith(".js") for name in names):
        problems.append(f"no JavaScript bundle under {ASSETS}")
    return problems


def main(argv: list[str]) -> int:
    if not argv:
        print("usage: check_wheel_ui.py WHEEL [WHEEL ...]", file=sys.stderr)
        return 2
    failed = False
    for arg in argv:
        for problem in missing_ui(Path(arg)):
            print(f"{arg}: {problem}", file=sys.stderr)
            failed = True
    if not failed:
        print("web console present in", ", ".join(argv))
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
```

- [ ] **Step 4: Ignore build output and include it in the wheel**

Append to `.gitignore`:

```gitignore

# Web console: dependencies, test output, and the build copied into the Python package
web/node_modules/
web/test-results/
web/playwright-report/
src/rag_engine/api/ui_static/
```

In `pyproject.toml`, add after the `[build-system]` table:

```toml
[tool.hatch.build]
# Git-ignored build output of the web console (npm --prefix web run build).
artifacts = ["src/rag_engine/api/ui_static/**"]
```

- [ ] **Step 5: Run the tests**

Run: `uv run pytest tests/unit/test_check_wheel_ui.py -q`
Expected: 3 passed.

- [ ] **Step 6: Commit**

```bash
uv run ruff check src tests scripts && uv run ruff format --check src tests scripts
git add .gitignore pyproject.toml scripts/check_wheel_ui.py tests/unit/test_check_wheel_ui.py
git commit -m "Include the built web console in the wheel and check for it"
```

The end-to-end wheel check (build the UI, `uv build`, run the script) happens in Task 5 Step 9 once there is a UI to build.

---

### Task 5: Scaffold the web app

**Files:**
- Create: `web/package.json`, `web/tsconfig.json`, `web/vite.config.ts`, `web/eslint.config.js`, `web/index.html`, `web/src/main.tsx`, `web/src/App.tsx`, `web/src/test/setup.ts`, `web/src/App.test.tsx`
- Generated: `web/package-lock.json`

- [ ] **Step 1: Create `web/package.json`**

```json
{
  "name": "rag-engine-console",
  "private": true,
  "version": "0.0.0",
  "type": "module",
  "engines": {
    "node": ">=22"
  },
  "scripts": {
    "dev": "vite",
    "build": "tsc --noEmit && vite build",
    "typecheck": "tsc --noEmit",
    "lint": "eslint .",
    "test": "vitest run",
    "test:watch": "vitest"
  }
}
```

- [ ] **Step 2: Install dependencies**

Run from `web/`:

```bash
npm install react@^19.3.1 react-dom@^19.3.1 react-router@^8.5.3 @tanstack/react-query@^5.108.4 lucide-react@^1.84.0 @fontsource/ibm-plex-sans@^5.3.0 @fontsource/jetbrains-mono@^5.3.0
npm install --save-dev typescript@~6.0.3 vite@^8.4.0 @vitejs/plugin-react@^6.3.0 vitest@^5.1.2 jsdom@^31.0.1 @testing-library/react@^16.3.3 @testing-library/dom@^10.4.2 @testing-library/jest-dom@^8.0.0 @testing-library/user-event@^14.6.13 axe-core@^4.14.1 eslint@^10.16.0 @eslint/js@^10.0.1 typescript-eslint@^8.74.0 eslint-plugin-react-hooks@^7.1.1 globals@^17.14.0 @types/react@^19.3.3 @types/react-dom@^19.3.0 @types/node@^22.20.7
```

TypeScript stays on 6.0 because `typescript-eslint` 8.74 supports TypeScript below 6.1. `eslint-plugin-react` is not used because it does not support ESLint 10; the one React rule we need is written with ESLint's built-in `no-restricted-syntax`.

Expected: `package-lock.json` created, no `ERESOLVE` errors.

- [ ] **Step 3: Create `web/tsconfig.json`**

```json
{
  "compilerOptions": {
    "target": "ES2022",
    "lib": ["ES2023", "DOM", "DOM.Iterable"],
    "module": "ESNext",
    "moduleResolution": "Bundler",
    "jsx": "react-jsx",
    "strict": true,
    "noUncheckedIndexedAccess": true,
    "noUnusedLocals": true,
    "noUnusedParameters": true,
    "verbatimModuleSyntax": true,
    "isolatedModules": true,
    "skipLibCheck": true,
    "noEmit": true,
    "types": ["vite/client", "node"]
  },
  "include": ["src", "vite.config.ts"]
}
```

- [ ] **Step 4: Create `web/vite.config.ts`**

```ts
import react from "@vitejs/plugin-react";
import { defineConfig } from "vitest/config";

export default defineConfig({
  base: "/ui/",
  plugins: [react()],
  build: {
    outDir: "../src/rag_engine/api/ui_static",
    emptyOutDir: true,
    // Fonts and images stay files: the CSP allows no data: fonts and no inline scripts.
    assetsInlineLimit: 0,
    modulePreload: { polyfill: false },
  },
  server: {
    proxy: { "/api": "http://127.0.0.1:8000" },
  },
  test: {
    environment: "jsdom",
    setupFiles: ["./src/test/setup.ts"],
    css: false,
  },
});
```

- [ ] **Step 5: Create `web/eslint.config.js`**

```js
import js from "@eslint/js";
import reactHooks from "eslint-plugin-react-hooks";
import { defineConfig } from "eslint/config";
import globals from "globals";
import tseslint from "typescript-eslint";

export default defineConfig(
  { ignores: ["node_modules/", "test-results/", "playwright-report/"] },
  js.configs.recommended,
  tseslint.configs.recommended,
  {
    files: ["**/*.{ts,tsx}"],
    languageOptions: { globals: globals.browser },
    plugins: { "react-hooks": reactHooks },
    rules: {
      "react-hooks/rules-of-hooks": "error",
      "react-hooks/exhaustive-deps": "error",
      "no-restricted-syntax": [
        "error",
        {
          selector: "JSXAttribute[name.name='dangerouslySetInnerHTML']",
          message: "Render document text and answers as text; never inject HTML.",
        },
      ],
    },
  },
);
```

- [ ] **Step 6: Create the entry files**

`web/index.html`:

```html
<!doctype html>
<html lang="en">
  <head>
    <meta charset="UTF-8" />
    <meta name="viewport" content="width=device-width, initial-scale=1" />
    <meta name="color-scheme" content="light dark" />
    <link rel="icon" href="data:," />
    <title>rag-engine console</title>
  </head>
  <body>
    <div id="root"></div>
    <script type="module" src="/src/main.tsx"></script>
  </body>
</html>
```

`web/src/App.tsx`:

```tsx
export function App() {
  return (
    <main>
      <h1>rag-engine console</h1>
    </main>
  );
}
```

`web/src/main.tsx`:

```tsx
import { StrictMode } from "react";
import { createRoot } from "react-dom/client";
import { App } from "./App";

const root = document.getElementById("root");
if (!root) {
  throw new Error("missing #root element");
}
createRoot(root).render(
  <StrictMode>
    <App />
  </StrictMode>,
);
```

`web/src/test/setup.ts`:

```ts
import "@testing-library/jest-dom/vitest";
import { cleanup } from "@testing-library/react";
import { afterEach, vi } from "vitest";

afterEach(() => {
  cleanup();
  sessionStorage.clear();
  localStorage.clear();
  document.documentElement.removeAttribute("data-theme");
  vi.unstubAllGlobals();
  vi.restoreAllMocks();
});
```

- [ ] **Step 7: Write a smoke test and run it**

`web/src/App.test.tsx`:

```tsx
import { render, screen } from "@testing-library/react";
import { expect, test } from "vitest";
import { App } from "./App";

test("renders the console heading", () => {
  render(<App />);
  expect(screen.getByRole("heading", { name: "rag-engine console" })).toBeInTheDocument();
});
```

Run: `npm test`
Expected: 1 passed.

- [ ] **Step 8: Lint, type check, build**

Run: `npm run lint && npm run typecheck && npm run build`
Expected: no lint or type errors; Vite writes `../src/rag_engine/api/ui_static/index.html` and `assets/index-*.js`.

- [ ] **Step 9: Check the console end to end through the wheel**

Run from the repository root:

```bash
uv run pytest tests/integration/test_ui.py -q
uv build --wheel
python scripts/check_wheel_ui.py dist/*.whl
```

Expected: tests pass; `web console present in dist/rag_engine-0.1.0-py3-none-any.whl`.

Then start the server and load the page:

```bash
uv run rag-engine serve
```

Open `http://127.0.0.1:8000/ui/` in a browser. Expected: the heading "rag-engine console", no errors in the browser console (in particular no CSP violations). Stop the server.

- [ ] **Step 10: Commit**

```bash
git add web/package.json web/package-lock.json web/tsconfig.json web/vite.config.ts web/eslint.config.js web/index.html web/src
git commit -m "Scaffold the web console with Vite, React and TypeScript"
```

---

### Task 6: Design tokens, fonts and base styles

**Files:**
- Create: `web/src/lib/contrast.ts`, `web/src/lib/contrast.test.ts`, `web/src/styles/tokens.css`, `web/src/styles/tokens.test.ts`, `web/src/styles/base.css`
- Modify: `web/src/main.tsx`

- [ ] **Step 1: Write the failing tests for the contrast helpers**

`web/src/lib/contrast.test.ts`:

```ts
// @vitest-environment node
import { describe, expect, test } from "vitest";
import { contrastRatio, parseTokens, relativeLuminance } from "./contrast";

describe("relativeLuminance", () => {
  test("black and white are the extremes", () => {
    expect(relativeLuminance("#000000")).toBe(0);
    expect(relativeLuminance("#ffffff")).toBeCloseTo(1, 10);
  });

  test("rejects malformed colours", () => {
    expect(() => relativeLuminance("blue")).toThrow("expected a #rrggbb colour");
  });
});

describe("contrastRatio", () => {
  test("black on white is 21:1 in either order", () => {
    expect(contrastRatio("#000000", "#ffffff")).toBeCloseTo(21, 5);
    expect(contrastRatio("#ffffff", "#000000")).toBeCloseTo(21, 5);
  });

  test("matches a known WCAG value", () => {
    expect(contrastRatio("#767676", "#ffffff")).toBeCloseTo(4.54, 2);
  });
});

describe("parseTokens", () => {
  test("reads light-dark() custom properties", () => {
    const css = ":root { --page: light-dark(#faf8f3, #1a1815); --space-1: 4px; }";
    expect(parseTokens(css)).toEqual({ page: { light: "#faf8f3", dark: "#1a1815" } });
  });
});
```

- [ ] **Step 2: Run them to verify they fail**

Run: `npm test -- src/lib/contrast.test.ts`
Expected: FAIL, cannot resolve `./contrast`.

- [ ] **Step 3: Implement `web/src/lib/contrast.ts`**

```ts
/** WCAG 2.x relative luminance and contrast ratio, and a reader for the token file. */

const HEX = /^#([0-9a-f]{6})$/i;

function channel(value: number): number {
  const c = value / 255;
  return c <= 0.04045 ? c / 12.92 : ((c + 0.055) / 1.055) ** 2.4;
}

export function relativeLuminance(hex: string): number {
  const match = HEX.exec(hex);
  if (!match?.[1]) {
    throw new Error(`expected a #rrggbb colour, got ${hex}`);
  }
  const digits = match[1];
  const [r, g, b] = [0, 2, 4].map((i) => channel(parseInt(digits.slice(i, i + 2), 16)));
  return 0.2126 * (r ?? 0) + 0.7152 * (g ?? 0) + 0.0722 * (b ?? 0);
}

export function contrastRatio(a: string, b: string): number {
  const [lighter, darker] = [relativeLuminance(a), relativeLuminance(b)].sort((x, y) => y - x);
  return ((lighter ?? 0) + 0.05) / ((darker ?? 0) + 0.05);
}

export type TokenTable = Record<string, { light: string; dark: string }>;

const TOKEN = /--([a-z0-9-]+):\s*light-dark\(\s*(#[0-9a-f]{6})\s*,\s*(#[0-9a-f]{6})\s*\)/gi;

export function parseTokens(css: string): TokenTable {
  const table: TokenTable = {};
  for (const [, name, light, dark] of css.matchAll(TOKEN)) {
    if (name && light && dark) {
      table[name] = { light: light.toLowerCase(), dark: dark.toLowerCase() };
    }
  }
  return table;
}
```

- [ ] **Step 4: Run the tests to verify they pass**

Run: `npm test -- src/lib/contrast.test.ts`
Expected: 5 passed.

- [ ] **Step 5: Write the token contrast test**

`web/src/styles/tokens.test.ts`:

```ts
// @vitest-environment node
import { readFileSync } from "node:fs";
import { describe, expect, test } from "vitest";
import { contrastRatio, parseTokens } from "../lib/contrast";

const tokens = parseTokens(readFileSync(new URL("./tokens.css", import.meta.url), "utf8"));

// [foreground, background]: body text, captions, links and state text must reach 4.5:1.
const TEXT_PAIRS: Array<[string, string]> = [
  ["text", "page"],
  ["text", "surface"],
  ["text", "panel"],
  ["text", "cite-bg"],
  ["text-secondary", "page"],
  ["text-secondary", "surface"],
  ["text-secondary", "panel"],
  ["text-muted", "page"],
  ["text-muted", "surface"],
  ["text-muted", "panel"],
  ["accent", "page"],
  ["accent", "surface"],
  ["accent", "panel"],
  ["on-accent", "accent"],
  ["success", "page"],
  ["success", "surface"],
  ["success", "panel"],
  ["warning", "page"],
  ["warning", "surface"],
  ["warning", "panel"],
  ["danger", "page"],
  ["danger", "surface"],
  ["danger", "panel"],
];

// Boundaries that identify a control (input borders, focus ring) must reach 3:1.
const UI_PAIRS: Array<[string, string]> = [
  ["control-border", "surface"],
  ["control-border", "page"],
  ["accent", "surface"],
];

function ratio(mode: "light" | "dark", fg: string, bg: string): number {
  const f = tokens[fg];
  const b = tokens[bg];
  if (!f || !b) {
    throw new Error(`missing token --${f ? bg : fg}`);
  }
  return contrastRatio(f[mode], b[mode]);
}

describe.each(["light", "dark"] as const)("%s theme", (mode) => {
  test.each(TEXT_PAIRS)("text --%s on --%s reaches 4.5:1", (fg, bg) => {
    expect(ratio(mode, fg, bg)).toBeGreaterThanOrEqual(4.5);
  });

  test.each(UI_PAIRS)("control --%s on --%s reaches 3:1", (fg, bg) => {
    expect(ratio(mode, fg, bg)).toBeGreaterThanOrEqual(3);
  });
});
```

Run: `npm test -- src/styles/tokens.test.ts`
Expected: FAIL, `tokens.css` does not exist.

- [ ] **Step 6: Create `web/src/styles/tokens.css`**

The values below are the spec's palette with four adjustments that the contrast test requires: `--text-muted` light `#6f6862` and dark `#948e86`, `--success` light `#13733a`, `--warning` light `#a3480a`, plus the new `--control-border` and `--on-accent` tokens.

```css
/* Design tokens. Components use these names only; never raw colours. */
:root {
  color-scheme: light dark;

  --page: light-dark(#faf8f3, #1a1815);
  --surface: light-dark(#ffffff, #24211c);
  --panel: light-dark(#f1ede3, #1f1c18);
  --border: light-dark(#e7e2d6, #3a352e);
  --border-strong: light-dark(#d6d0c2, #4a443b);
  --control-border: light-dark(#8c857b, #7a7369);
  --text: light-dark(#1c1917, #f5f3ee);
  --text-secondary: light-dark(#57534e, #a8a29e);
  --text-muted: light-dark(#6f6862, #948e86);
  --accent: light-dark(#1d4ed8, #60a5fa);
  --on-accent: light-dark(#ffffff, #0f172a);
  --cite-bg: light-dark(#dbeafe, #1e3a5f);
  --success: light-dark(#13733a, #4ade80);
  --warning: light-dark(#a3480a, #fbbf24);
  --danger: light-dark(#b91c1c, #f87171);

  --font-sans: "IBM Plex Sans", system-ui, sans-serif;
  --font-mono: "JetBrains Mono", ui-monospace, monospace;
  --text-xs: 0.75rem;
  --text-sm: 0.875rem;
  --text-md: 0.9375rem;
  --text-lg: 1rem;
  --text-xl: 1.25rem;
  --weight-regular: 400;
  --weight-medium: 500;

  --space-1: 4px;
  --space-2: 8px;
  --space-3: 12px;
  --space-4: 16px;
  --space-6: 24px;
  --space-8: 32px;
  --radius-control: 6px;
  --radius-panel: 8px;
  --duration: 160ms;
}

:root[data-theme="light"] {
  color-scheme: light;
}

:root[data-theme="dark"] {
  color-scheme: dark;
}
```

Run: `npm test -- src/styles/tokens.test.ts`
Expected: 52 passed (23 text pairs and 3 control pairs, in each theme).

- [ ] **Step 7: Create `web/src/styles/base.css`**

```css
*,
*::before,
*::after {
  box-sizing: border-box;
}

html,
body {
  margin: 0;
  background: var(--page);
  color: var(--text);
  font-family: var(--font-sans);
  font-size: var(--text-sm);
  line-height: 1.5;
}

h1 {
  font-size: var(--text-xl);
  font-weight: var(--weight-medium);
  margin: 0 0 var(--space-4);
}

h2 {
  font-size: var(--text-lg);
  font-weight: var(--weight-medium);
  margin: 0 0 var(--space-3);
}

a {
  color: var(--accent);
}

button,
input,
select,
textarea {
  font: inherit;
  color: inherit;
}

input,
select,
textarea {
  background: var(--surface);
  border: 1px solid var(--control-border);
  border-radius: var(--radius-control);
  padding: var(--space-1) var(--space-2);
  min-height: 32px;
}

button {
  background: var(--surface);
  border: 1px solid var(--control-border);
  border-radius: var(--radius-control);
  padding: var(--space-1) var(--space-3);
  min-height: 32px;
  cursor: pointer;
  transition: background-color var(--duration) ease-out;
}

button:hover {
  background: var(--panel);
}

button.primary {
  background: var(--accent);
  border-color: var(--accent);
  color: var(--on-accent);
}

:focus-visible {
  outline: 2px solid var(--accent);
  outline-offset: 2px;
}

.mono {
  font-family: var(--font-mono);
  font-size: var(--text-xs);
  font-variant-numeric: tabular-nums;
}

.visually-hidden {
  position: absolute;
  width: 1px;
  height: 1px;
  overflow: hidden;
  clip-path: inset(50%);
  white-space: nowrap;
}

@media (prefers-reduced-motion: reduce) {
  *,
  *::before,
  *::after {
    transition: none !important;
    animation: none !important;
  }
}
```

- [ ] **Step 8: Load fonts and styles**

Replace the imports at the top of `web/src/main.tsx` with:

```tsx
import "@fontsource/ibm-plex-sans/400.css";
import "@fontsource/ibm-plex-sans/500.css";
import "@fontsource/jetbrains-mono/400.css";
import "./styles/tokens.css";
import "./styles/base.css";
import { StrictMode } from "react";
import { createRoot } from "react-dom/client";
import { App } from "./App";
```

- [ ] **Step 9: Verify and commit**

Run: `npm run lint && npm run typecheck && npm test && npm run build`
Expected: all pass; `ui_static/assets/` contains `.woff2` files and one `.css` file.

```bash
git add web/src
git commit -m "Add the console's design tokens, fonts and base styles"
```

---

### Task 7: API errors, client and types

**Files:**
- Create: `web/src/lib/apiKey.ts`, `web/src/lib/apiKey.test.ts`, `web/src/api/errors.ts`, `web/src/api/client.ts`, `web/src/api/client.test.ts`, `web/src/api/types.ts`, `web/src/test/fetch.ts`

- [ ] **Step 1: Write the failing API key tests**

`web/src/lib/apiKey.test.ts`:

```ts
import { expect, test } from "vitest";
import { clearApiKey, getApiKey, setApiKey } from "./apiKey";

test("the key lives in sessionStorage only", () => {
  expect(getApiKey()).toBeNull();
  setApiKey("  secret-key  ");
  expect(getApiKey()).toBe("secret-key");
  expect(sessionStorage.getItem("rag-engine.api-key")).toBe("secret-key");
  expect(localStorage.length).toBe(0);
});

test("an empty key clears it", () => {
  setApiKey("secret-key");
  setApiKey("   ");
  expect(getApiKey()).toBeNull();
  setApiKey("secret-key");
  clearApiKey();
  expect(getApiKey()).toBeNull();
});
```

Run: `npm test -- src/lib/apiKey.test.ts`
Expected: FAIL, cannot resolve `./apiKey`.

- [ ] **Step 2: Implement `web/src/lib/apiKey.ts`**

```ts
/** The API key typed into the console. Kept for this tab only and never written elsewhere. */

const STORAGE_KEY = "rag-engine.api-key";

export function getApiKey(): string | null {
  try {
    return sessionStorage.getItem(STORAGE_KEY);
  } catch {
    return null;
  }
}

export function setApiKey(value: string): void {
  const key = value.trim();
  if (key) {
    sessionStorage.setItem(STORAGE_KEY, key);
  } else {
    sessionStorage.removeItem(STORAGE_KEY);
  }
}

export function clearApiKey(): void {
  sessionStorage.removeItem(STORAGE_KEY);
}
```

Run: `npm test -- src/lib/apiKey.test.ts`
Expected: 2 passed.

- [ ] **Step 3: Create the fetch test helper**

`web/src/test/fetch.ts`:

```ts
import { vi } from "vitest";

export interface RecordedRequest {
  url: string;
  method: string;
  headers: Headers;
  body: BodyInit | null | undefined;
}

export function jsonResponse(body: unknown, status = 200, headers: HeadersInit = {}): Response {
  return new Response(JSON.stringify(body), {
    status,
    headers: { "Content-Type": "application/json", ...headers },
  });
}

/** Replace global fetch. `handler` answers each request; every request is recorded. */
export function mockFetch(handler: (request: RecordedRequest) => Response | Promise<Response>) {
  const requests: RecordedRequest[] = [];
  const fetchMock = vi.fn(async (input: RequestInfo | URL, init: RequestInit = {}) => {
    const request: RecordedRequest = {
      url: typeof input === "string" ? input : input instanceof URL ? input.href : input.url,
      method: init.method ?? "GET",
      headers: new Headers(init.headers),
      body: init.body,
    };
    requests.push(request);
    return handler(request);
  });
  vi.stubGlobal("fetch", fetchMock);
  return { requests, fetchMock };
}
```

- [ ] **Step 4: Write the failing client tests**

`web/src/api/client.test.ts`:

```ts
import { describe, expect, test } from "vitest";
import { jsonResponse, mockFetch } from "../test/fetch";
import { setApiKey } from "../lib/apiKey";
import { API_BASE, apiFetch, apiJson, newRequestId } from "./client";
import { ApiError } from "./errors";

describe("newRequestId", () => {
  test("is 32 hex characters, accepted by the server's X-Request-ID rule", () => {
    expect(newRequestId()).toMatch(/^[0-9a-f]{32}$/);
    expect(newRequestId()).not.toBe(newRequestId());
  });
});

describe("apiFetch", () => {
  test("prefixes the API path and sends a request ID", async () => {
    const { requests } = mockFetch(() => jsonResponse({ status: "ok" }));
    await apiFetch("/health");
    expect(requests[0]?.url).toBe(`${API_BASE}/health`);
    expect(requests[0]?.headers.get("X-Request-ID")).toMatch(/^[0-9a-f]{32}$/);
    expect(requests[0]?.headers.has("X-API-Key")).toBe(false);
  });

  test("sends the stored API key", async () => {
    setApiKey("secret-key");
    const { requests } = mockFetch(() => jsonResponse({}));
    await apiFetch("/collections");
    expect(requests[0]?.headers.get("X-API-Key")).toBe("secret-key");
  });

  test("turns the error envelope into an ApiError", async () => {
    mockFetch(() =>
      jsonResponse(
        {
          error: {
            code: "collection_not_found",
            message: "Collection 'x' does not exist.",
            request_id: "req-1",
          },
        },
        404,
      ),
    );
    const error = await apiFetch("/collections/x").catch((e: unknown) => e);
    expect(error).toBeInstanceOf(ApiError);
    expect(error).toMatchObject({
      status: 404,
      code: "collection_not_found",
      message: "Collection 'x' does not exist.",
      requestId: "req-1",
    });
    expect((error as ApiError).needsApiKey).toBe(false);
  });

  test("401 and 403 ask for an API key", async () => {
    mockFetch(() =>
      jsonResponse({ error: { code: "unauthorized", message: "missing key", request_id: "r" } }, 401),
    );
    const error = (await apiFetch("/collections").catch((e: unknown) => e)) as ApiError;
    expect(error.needsApiKey).toBe(true);
  });

  test("a non-JSON error still becomes an ApiError with the sent request ID", async () => {
    const { requests } = mockFetch(() => new Response("Bad gateway", { status: 502 }));
    const error = (await apiFetch("/health").catch((e: unknown) => e)) as ApiError;
    expect(error.code).toBe("http_error");
    expect(error.status).toBe(502);
    expect(error.requestId).toBe(requests[0]?.headers.get("X-Request-ID"));
  });

  test("a network failure becomes network_error with status 0", async () => {
    mockFetch(() => {
      throw new TypeError("Failed to fetch");
    });
    const error = (await apiFetch("/health").catch((e: unknown) => e)) as ApiError;
    expect(error).toMatchObject({ status: 0, code: "network_error" });
    expect(error.message).toBe("Can't reach the server.");
  });

  test("an aborted request rethrows the AbortError", async () => {
    mockFetch(() => {
      throw new DOMException("aborted", "AbortError");
    });
    const error = await apiFetch("/health").catch((e: unknown) => e);
    expect(error).toBeInstanceOf(DOMException);
    expect((error as DOMException).name).toBe("AbortError");
  });
});

describe("apiJson", () => {
  test("parses JSON and returns undefined for 204", async () => {
    mockFetch((request) =>
      request.method === "DELETE" ? new Response(null, { status: 204 }) : jsonResponse({ a: 1 }),
    );
    await expect(apiJson<{ a: number }>("/x")).resolves.toEqual({ a: 1 });
    await expect(apiJson("/x", { method: "DELETE" })).resolves.toBeUndefined();
  });
});
```

Run: `npm test -- src/api/client.test.ts`
Expected: FAIL, cannot resolve `./client`.

- [ ] **Step 5: Implement `web/src/api/errors.ts`**

```ts
/** An error from the REST API, built from its `{"error": {...}}` envelope. */

export interface ApiErrorInit {
  status: number;
  code: string;
  message: string;
  requestId: string | null;
  details?: unknown;
}

interface ErrorEnvelope {
  error?: { code?: string; message?: string; request_id?: string | null; details?: unknown };
}

export class ApiError extends Error {
  readonly status: number;
  readonly code: string;
  readonly requestId: string | null;
  readonly details: unknown;

  constructor(init: ApiErrorInit) {
    super(init.message);
    this.name = "ApiError";
    this.status = init.status;
    this.code = init.code;
    this.requestId = init.requestId;
    this.details = init.details;
  }

  /** The server rejected or lacks the API key; the console should ask for one. */
  get needsApiKey(): boolean {
    return this.status === 401 || this.status === 403;
  }

  static async fromResponse(response: Response, sentRequestId: string | null): Promise<ApiError> {
    const requestId = response.headers.get("X-Request-ID") ?? sentRequestId;
    try {
      const body = (await response.json()) as ErrorEnvelope;
      if (body.error?.code && body.error.message) {
        return new ApiError({
          status: response.status,
          code: body.error.code,
          message: body.error.message,
          requestId: body.error.request_id ?? requestId,
          details: body.error.details,
        });
      }
    } catch {
      // Not JSON: fall through to a generic error.
    }
    return new ApiError({
      status: response.status,
      code: "http_error",
      message: `The server answered ${response.status} ${response.statusText}`.trim(),
      requestId,
    });
  }
}
```

- [ ] **Step 6: Implement `web/src/api/client.ts`**

```ts
import { getApiKey } from "../lib/apiKey";
import { ApiError } from "./errors";

export const API_BASE = "/api/v1";

/** 32 hex characters. getRandomValues works on plain-HTTP origins, unlike randomUUID. */
export function newRequestId(): string {
  const bytes = crypto.getRandomValues(new Uint8Array(16));
  return Array.from(bytes, (b) => b.toString(16).padStart(2, "0")).join("");
}

function buildHeaders(init: HeadersInit | undefined): Headers {
  const headers = new Headers(init);
  const key = getApiKey();
  if (key) {
    headers.set("X-API-Key", key);
  }
  if (!headers.has("X-Request-ID")) {
    headers.set("X-Request-ID", newRequestId());
  }
  return headers;
}

export async function apiFetch(path: string, init: RequestInit = {}): Promise<Response> {
  const headers = buildHeaders(init.headers);
  const requestId = headers.get("X-Request-ID");
  let response: Response;
  try {
    response = await fetch(`${API_BASE}${path}`, { ...init, headers });
  } catch (cause) {
    if (cause instanceof DOMException && cause.name === "AbortError") {
      throw cause;
    }
    throw new ApiError({
      status: 0,
      code: "network_error",
      message: "Can't reach the server.",
      requestId,
    });
  }
  if (!response.ok) {
    throw await ApiError.fromResponse(response, requestId);
  }
  return response;
}

export async function apiJson<T>(path: string, init: RequestInit = {}): Promise<T> {
  const response = await apiFetch(path, init);
  if (response.status === 204) {
    return undefined as T;
  }
  return (await response.json()) as T;
}
```

- [ ] **Step 7: Create `web/src/api/types.ts`**

These mirror `src/rag_engine/core/models.py` and `src/rag_engine/api/schemas.py` for the endpoints this plan uses; plan 2 adds the rest.

```ts
/** TypeScript mirrors of the REST API models (see docs/api/rest.md). */

export interface Page<T> {
  items: T[];
  limit: number;
  offset: number;
  next_offset: number | null;
}

export interface CollectionInfo {
  name: string;
  embedding_provider: string;
  embedding_model: string;
  dimension: number;
  metric: "cosine" | "dot" | "euclidean";
  created_at: string;
  document_count: number;
  chunk_count: number;
}

export type CollectionPage = Page<CollectionInfo>;
```

Check the `metric` values against `DistanceMetric` in `src/rag_engine/core/models.py:49` and correct the union if they differ.

- [ ] **Step 8: Run the tests and commit**

Run: `npm run lint && npm run typecheck && npm test`
Expected: all pass (client: 9 tests).

```bash
git add web/src
git commit -m "Add the console's API client with error mapping"
```

---

### Task 8: Server-sent events parser

**Files:**
- Create: `web/src/api/sse.ts`, `web/src/api/sse.test.ts`

- [ ] **Step 1: Write the failing tests**

`web/src/api/sse.test.ts`:

```ts
// @vitest-environment node
import { describe, expect, test } from "vitest";
import { readSse, SseParser, type SseEvent } from "./sse";

describe("SseParser", () => {
  test("parses complete events", () => {
    const parser = new SseParser();
    expect(parser.feed('event: delta\ndata: "Hel"\n\nevent: delta\ndata: "lo"\n\n')).toEqual([
      { event: "delta", data: '"Hel"' },
      { event: "delta", data: '"lo"' },
    ]);
  });

  test("buffers events split across chunks", () => {
    const parser = new SseParser();
    expect(parser.feed("event: retr")).toEqual([]);
    expect(parser.feed('ieval\ndata: {"a"')).toEqual([]);
    expect(parser.feed(": 1}\n")).toEqual([]);
    expect(parser.feed("\n")).toEqual([{ event: "retrieval", data: '{"a": 1}' }]);
  });

  test("handles CRLF, including a CR at the end of a chunk", () => {
    const parser = new SseParser();
    expect(parser.feed("event: answer\r")).toEqual([]);
    expect(parser.feed("\ndata: {}\r\n\r\n")).toEqual([{ event: "answer", data: "{}" }]);
  });

  test("joins multi-line data, ignores comments, defaults the event name", () => {
    const parser = new SseParser();
    expect(parser.feed(": keep-alive\ndata: line 1\ndata: line 2\n\n")).toEqual([
      { event: "message", data: "line 1\nline 2" },
    ]);
  });

  test("strips one leading space only, and skips blocks without data", () => {
    const parser = new SseParser();
    expect(parser.feed("event: x\n\ndata:  two spaces\n\n")).toEqual([
      { event: "message", data: " two spaces" },
    ]);
  });
});

function streamOf(chunks: string[]): ReadableStream<Uint8Array> {
  const encoder = new TextEncoder();
  return new ReadableStream({
    start(controller) {
      for (const chunk of chunks) {
        controller.enqueue(encoder.encode(chunk));
      }
      controller.close();
    },
  });
}

describe("readSse", () => {
  test("delivers events in order, including an error event mid-stream", async () => {
    const seen: SseEvent[] = [];
    await readSse(
      streamOf(['event: delta\ndata: "a"\n', '\nevent: error\ndata: {"code": "x"}\n\n']),
      (event) => seen.push(event),
    );
    expect(seen).toEqual([
      { event: "delta", data: '"a"' },
      { event: "error", data: '{"code": "x"}' },
    ]);
  });

  test("decodes multi-byte characters split across chunks", async () => {
    const bytes = new TextEncoder().encode('data: "café"\n\n');
    const cut = bytes.indexOf(0xc3) + 1;
    const stream = new ReadableStream<Uint8Array>({
      start(controller) {
        controller.enqueue(bytes.slice(0, cut));
        controller.enqueue(bytes.slice(cut));
        controller.close();
      },
    });
    const seen: SseEvent[] = [];
    await readSse(stream, (event) => seen.push(event));
    expect(seen).toEqual([{ event: "message", data: '"café"' }]);
  });

  test("discards an incomplete event at the end of the stream", async () => {
    const seen: SseEvent[] = [];
    await readSse(streamOf(['data: "done"\n\ndata: "cut off"\n']), (event) => seen.push(event));
    expect(seen).toEqual([{ event: "message", data: '"done"' }]);
  });
});
```

Run: `npm test -- src/api/sse.test.ts`
Expected: FAIL, cannot resolve `./sse`.

- [ ] **Step 2: Implement `web/src/api/sse.ts`**

```ts
/**
 * Incremental parser for text/event-stream. The console reads streams with fetch rather than
 * EventSource because EventSource can neither POST nor send the API key header.
 */

export interface SseEvent {
  event: string;
  data: string;
}

function parseBlock(block: string): SseEvent | null {
  let event = "message";
  const data: string[] = [];
  for (const line of block.split("\n")) {
    if (line === "" || line.startsWith(":")) {
      continue;
    }
    const colon = line.indexOf(":");
    const field = colon === -1 ? line : line.slice(0, colon);
    let value = colon === -1 ? "" : line.slice(colon + 1);
    if (value.startsWith(" ")) {
      value = value.slice(1);
    }
    if (field === "event") {
      event = value;
    } else if (field === "data") {
      data.push(value);
    }
  }
  return data.length > 0 ? { event, data: data.join("\n") } : null;
}

export class SseParser {
  private buffer = "";
  private pendingCr = false;

  /** Add decoded text; return the events it completed. */
  feed(chunk: string): SseEvent[] {
    let text = (this.pendingCr ? "\r" : "") + chunk;
    this.pendingCr = text.endsWith("\r");
    if (this.pendingCr) {
      text = text.slice(0, -1);
    }
    this.buffer += text.replace(/\r\n?/g, "\n");
    const events: SseEvent[] = [];
    let boundary = this.buffer.indexOf("\n\n");
    while (boundary !== -1) {
      const event = parseBlock(this.buffer.slice(0, boundary));
      if (event) {
        events.push(event);
      }
      this.buffer = this.buffer.slice(boundary + 2);
      boundary = this.buffer.indexOf("\n\n");
    }
    return events;
  }
}

/** Read a response body to the end, calling `onEvent` for each complete event. */
export async function readSse(
  body: ReadableStream<Uint8Array>,
  onEvent: (event: SseEvent) => void,
): Promise<void> {
  const reader = body.getReader();
  const decoder = new TextDecoder();
  const parser = new SseParser();
  try {
    for (;;) {
      const { done, value } = await reader.read();
      if (done) {
        break;
      }
      for (const event of parser.feed(decoder.decode(value, { stream: true }))) {
        onEvent(event);
      }
    }
    for (const event of parser.feed(decoder.decode())) {
      onEvent(event);
    }
  } finally {
    reader.releaseLock();
  }
}
```

- [ ] **Step 3: Run the tests and commit**

Run: `npm test -- src/api/sse.test.ts`
Expected: 8 passed.

Run: `npm run lint && npm run typecheck`

```bash
git add web/src/api/sse.ts web/src/api/sse.test.ts
git commit -m "Add an incremental server-sent events parser"
```

---

### Task 9: Locate citation excerpts in chunk text

The server builds an excerpt from sentences of the cited context text and appends `…` when it truncates (`src/rag_engine/grounding/citations.py:44-67`). The Evidence pane highlights that excerpt inside the chunk.

**Files:**
- Create: `web/src/lib/highlight.ts`, `web/src/lib/highlight.test.ts`

- [ ] **Step 1: Write the failing tests**

`web/src/lib/highlight.test.ts`:

```ts
// @vitest-environment node
import { describe, expect, test } from "vitest";
import { findExcerpt } from "./highlight";

const TEXT = "Intro.  In a trial of 1,040 patients,\nezetimibe reduced LDL-C by 20.4%. Outro.";

function slice(text: string, span: { start: number; end: number } | null): string | null {
  return span ? text.slice(span.start, span.end) : null;
}

describe("findExcerpt", () => {
  test("finds an exact match", () => {
    expect(slice(TEXT, findExcerpt(TEXT, "Outro."))).toBe("Outro.");
  });

  test("ignores a trailing ellipsis added by truncation", () => {
    expect(slice(TEXT, findExcerpt(TEXT, "ezetimibe reduced…"))).toBe("ezetimibe reduced");
  });

  test("matches across different whitespace and maps back to the original text", () => {
    const span = findExcerpt(TEXT, "In a trial of 1,040 patients, ezetimibe reduced LDL-C");
    expect(slice(TEXT, span)).toBe("In a trial of 1,040 patients,\nezetimibe reduced LDL-C");
  });

  test("returns the first occurrence of repeated text", () => {
    expect(findExcerpt("abc abc", "abc")).toEqual({ start: 0, end: 3 });
  });

  test("returns null when the excerpt is absent or empty", () => {
    expect(findExcerpt(TEXT, "not in the text")).toBeNull();
    expect(findExcerpt(TEXT, " … ")).toBeNull();
  });
});
```

Run: `npm test -- src/lib/highlight.test.ts`
Expected: FAIL, cannot resolve `./highlight`.

- [ ] **Step 2: Implement `web/src/lib/highlight.ts`**

```ts
/** Find where a citation excerpt sits inside a chunk's text. */

export interface Span {
  start: number;
  end: number;
}

interface Normalized {
  text: string;
  /** map[i] is the index in the original text of normalized character i. */
  map: number[];
}

function collapseWhitespace(text: string): Normalized {
  let out = "";
  const map: number[] = [];
  let inSpace = false;
  for (let i = 0; i < text.length; i++) {
    const ch = text.charAt(i);
    if (/\s/.test(ch)) {
      if (!inSpace && out.length > 0) {
        out += " ";
        map.push(i);
      }
      inSpace = true;
    } else {
      out += ch;
      map.push(i);
      inSpace = false;
    }
  }
  if (out.endsWith(" ")) {
    out = out.slice(0, -1);
    map.pop();
  }
  return { text: out, map };
}

export function findExcerpt(text: string, excerpt: string): Span | null {
  const needle = excerpt.replace(/…\s*$/u, "").trim();
  if (!needle) {
    return null;
  }
  const exact = text.indexOf(needle);
  if (exact !== -1) {
    return { start: exact, end: exact + needle.length };
  }
  const haystack = collapseWhitespace(text);
  const pin = collapseWhitespace(needle).text;
  const at = haystack.text.indexOf(pin);
  if (at === -1) {
    return null;
  }
  const start = haystack.map[at];
  const last = haystack.map[at + pin.length - 1];
  return start === undefined || last === undefined ? null : { start, end: last + 1 };
}
```

- [ ] **Step 3: Run the tests and commit**

Run: `npm test -- src/lib/highlight.test.ts`
Expected: 5 passed.

```bash
git add web/src/lib/highlight.ts web/src/lib/highlight.test.ts
git commit -m "Locate citation excerpts inside chunk text"
```

---

### Task 10: Theme preference

**Files:**
- Create: `web/src/lib/theme.ts`, `web/src/lib/theme.test.ts`
- Modify: `web/src/main.tsx`

- [ ] **Step 1: Write the failing tests**

`web/src/lib/theme.test.ts`:

```ts
import { expect, test } from "vitest";
import { applyTheme, readTheme, saveTheme } from "./theme";

test("defaults to the system theme", () => {
  expect(readTheme()).toBe("system");
});

test("saving light or dark sets data-theme and persists", () => {
  saveTheme("dark");
  expect(document.documentElement.dataset.theme).toBe("dark");
  expect(readTheme()).toBe("dark");
  saveTheme("light");
  expect(document.documentElement.dataset.theme).toBe("light");
});

test("saving system removes the attribute and the stored value", () => {
  saveTheme("dark");
  saveTheme("system");
  expect(document.documentElement.hasAttribute("data-theme")).toBe(false);
  expect(localStorage.getItem("rag-engine.theme")).toBeNull();
});

test("an unknown stored value falls back to system", () => {
  localStorage.setItem("rag-engine.theme", "sepia");
  expect(readTheme()).toBe("system");
  applyTheme(readTheme());
  expect(document.documentElement.hasAttribute("data-theme")).toBe(false);
});
```

Run: `npm test -- src/lib/theme.test.ts`
Expected: FAIL, cannot resolve `./theme`.

- [ ] **Step 2: Implement `web/src/lib/theme.ts`**

```ts
/** Light, dark or follow the operating system. Applied as data-theme on <html>. */

export type ThemePreference = "system" | "light" | "dark";

const STORAGE_KEY = "rag-engine.theme";

export function readTheme(): ThemePreference {
  try {
    const value = localStorage.getItem(STORAGE_KEY);
    return value === "light" || value === "dark" ? value : "system";
  } catch {
    return "system";
  }
}

export function applyTheme(preference: ThemePreference, root = document.documentElement): void {
  if (preference === "system") {
    root.removeAttribute("data-theme");
  } else {
    root.dataset.theme = preference;
  }
}

export function saveTheme(preference: ThemePreference): void {
  if (preference === "system") {
    localStorage.removeItem(STORAGE_KEY);
  } else {
    localStorage.setItem(STORAGE_KEY, preference);
  }
  applyTheme(preference);
}
```

- [ ] **Step 3: Apply the theme at startup**

In `web/src/main.tsx`, add `import { applyTheme, readTheme } from "./lib/theme";` after the `App` import and call `applyTheme(readTheme());` before `const root = ...`. (The CSP forbids an inline script in `index.html`, so the theme is applied from the bundle; a brief light flash before it loads is accepted.)

- [ ] **Step 4: Run the tests and commit**

Run: `npm run lint && npm run typecheck && npm test`
Expected: all pass.

```bash
git add web/src
git commit -m "Remember the console theme preference"
```

---

### Task 11: App shell with navigation, collection selector and API key prompt

**Files:**
- Create: `web/src/api/queryClient.ts`, `web/src/auth/authRequired.ts`, `web/src/hooks/useCollectionParam.ts`, `web/src/components/AppShell.tsx`, `web/src/components/AppShell.css`, `web/src/components/CollectionSelect.tsx`, `web/src/components/ApiKeyPrompt.tsx`, `web/src/components/ThemeToggle.tsx`, `web/src/pages/CollectionsPage.tsx`, `web/src/pages/PlaygroundPage.tsx`, `web/src/pages/IngestionPage.tsx`, `web/src/pages/SystemPage.tsx`, `web/src/pages/NotFoundPage.tsx`, `web/src/routes.tsx`, `web/src/test/render.tsx`, `web/src/test/axe.ts`, `web/src/components/AppShell.test.tsx`
- Modify: `web/src/App.tsx`, `web/src/App.test.tsx`

- [ ] **Step 1: Write the test helpers**

`web/src/test/axe.ts`:

```ts
import axe from "axe-core";
import { expect } from "vitest";

/** Fail on any axe violation. Colour contrast is covered by tokens.test.ts (jsdom has no layout). */
export async function expectNoAxeViolations(container: Element): Promise<void> {
  const results = await axe.run(container, { rules: { "color-contrast": { enabled: false } } });
  expect(results.violations.map((v) => `${v.id}: ${v.help} (${v.nodes.length})`)).toEqual([]);
}
```

`web/src/test/render.tsx`:

```tsx
import { QueryClientProvider } from "@tanstack/react-query";
import { render } from "@testing-library/react";
import { createMemoryRouter, RouterProvider } from "react-router";
import { createQueryClient } from "../api/queryClient";
import { routes } from "../routes";

/** Render the whole app at `path` with a fresh query client. */
export function renderApp(path: string) {
  const router = createMemoryRouter(routes, { initialEntries: [path] });
  const client = createQueryClient();
  const view = render(
    <QueryClientProvider client={client}>
      <RouterProvider router={router} />
    </QueryClientProvider>,
  );
  return { ...view, router, client };
}
```

- [ ] **Step 2: Write the failing shell tests**

`web/src/components/AppShell.test.tsx`:

```tsx
import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, test } from "vitest";
import { expectNoAxeViolations } from "../test/axe";
import { jsonResponse, mockFetch } from "../test/fetch";
import { renderApp } from "../test/render";

const COLLECTIONS = {
  items: [
    {
      name: "handbook",
      embedding_provider: "fastembed",
      embedding_model: "BAAI/bge-small-en-v1.5",
      dimension: 384,
      metric: "cosine",
      created_at: "2026-11-30T10:00:00Z",
      document_count: 12,
      chunk_count: 340,
    },
    {
      name: "scifact",
      embedding_provider: "fastembed",
      embedding_model: "BAAI/bge-small-en-v1.5",
      dimension: 384,
      metric: "cosine",
      created_at: "2026-11-29T10:00:00Z",
      document_count: 5183,
      chunk_count: 9921,
    },
  ],
  limit: 500,
  offset: 0,
  next_offset: null,
};

describe("AppShell", () => {
  test("shows navigation and redirects / to collections", async () => {
    mockFetch(() => jsonResponse(COLLECTIONS));
    const { router } = renderApp("/");
    const nav = screen.getByRole("navigation", { name: "Main" });
    for (const name of ["Collections", "Playground", "Ingestion", "System"]) {
      expect(within(nav).getByRole("link", { name })).toBeInTheDocument();
    }
    await waitFor(() => expect(router.state.location.pathname).toBe("/collections"));
    expect(within(nav).getByRole("link", { name: "Collections" })).toHaveAttribute(
      "aria-current",
      "page",
    );
  });

  test("the collection selector lists collections and keeps the choice in the URL", async () => {
    mockFetch(() => jsonResponse(COLLECTIONS));
    const { router } = renderApp("/playground");
    const select = await screen.findByRole("combobox", { name: "Collection" });
    await waitFor(() => expect(within(select).getAllByRole("option")).toHaveLength(3));
    await userEvent.selectOptions(select, "scifact");
    expect(router.state.location.search).toBe("?collection=scifact");
    await userEvent.click(screen.getByRole("link", { name: "System" }));
    expect(router.state.location.pathname).toBe("/system");
    expect(router.state.location.search).toBe("?collection=scifact");
  });

  test("asks for an API key on 401 and retries with it", async () => {
    const { requests } = mockFetch((request) =>
      request.headers.get("X-API-Key") === "secret-key"
        ? jsonResponse(COLLECTIONS)
        : jsonResponse({ error: { code: "unauthorized", message: "no key", request_id: "r1" } }, 401),
    );
    renderApp("/collections");
    const field = await screen.findByLabelText("API key");
    await userEvent.type(field, "secret-key");
    await userEvent.click(screen.getByRole("button", { name: "Save key" }));
    await waitFor(() => expect(screen.queryByLabelText("API key")).not.toBeInTheDocument());
    expect(requests.at(-1)?.headers.get("X-API-Key")).toBe("secret-key");
    expect(sessionStorage.getItem("rag-engine.api-key")).toBe("secret-key");
  });

  test("switches the theme", async () => {
    mockFetch(() => jsonResponse(COLLECTIONS));
    renderApp("/collections");
    await userEvent.selectOptions(screen.getByRole("combobox", { name: "Theme" }), "dark");
    expect(document.documentElement.dataset.theme).toBe("dark");
  });

  test("unknown paths show a not-found page inside the shell", () => {
    mockFetch(() => jsonResponse(COLLECTIONS));
    renderApp("/nowhere");
    expect(screen.getByRole("heading", { name: "Page not found" })).toBeInTheDocument();
    expect(screen.getByRole("navigation", { name: "Main" })).toBeInTheDocument();
  });

  test("has no accessibility violations", async () => {
    mockFetch(() => jsonResponse(COLLECTIONS));
    const { container } = renderApp("/collections");
    await screen.findByRole("combobox", { name: "Collection" });
    await expectNoAxeViolations(container);
  });
});
```

Run: `npm test -- src/components/AppShell.test.tsx`
Expected: FAIL, cannot resolve `../api/queryClient`.

- [ ] **Step 3: Implement auth reporting and the query client**

`web/src/auth/authRequired.ts`:

```ts
/** A tiny publish/subscribe channel: API calls report 401/403, the shell shows the key prompt. */

type Listener = () => void;
const listeners = new Set<Listener>();

export function reportAuthRequired(): void {
  for (const listener of listeners) {
    listener();
  }
}

export function onAuthRequired(listener: Listener): () => void {
  listeners.add(listener);
  return () => {
    listeners.delete(listener);
  };
}
```

`web/src/api/queryClient.ts`:

```ts
import { QueryCache, QueryClient } from "@tanstack/react-query";
import { reportAuthRequired } from "../auth/authRequired";
import { ApiError } from "./errors";

/** Reads retry network failures and server errors (up to 3 times, with backoff), never 4xx. */
export function shouldRetry(failureCount: number, error: unknown): boolean {
  if (failureCount >= 3) {
    return false;
  }
  return !(error instanceof ApiError) || error.status === 0 || error.status >= 500;
}

export function createQueryClient(): QueryClient {
  return new QueryClient({
    queryCache: new QueryCache({
      onError: (error) => {
        if (error instanceof ApiError && error.needsApiKey) {
          reportAuthRequired();
        }
      },
    }),
    defaultOptions: {
      queries: { retry: shouldRetry, staleTime: 5_000, refetchOnWindowFocus: false },
      mutations: { retry: false },
    },
  });
}
```

- [ ] **Step 4: Implement the collection parameter hook**

`web/src/hooks/useCollectionParam.ts`:

```ts
import { useCallback } from "react";
import { useSearchParams } from "react-router";

/** The active collection, kept in ?collection= so links can be shared. */
export function useCollectionParam(): [string | null, (name: string | null) => void] {
  const [params, setParams] = useSearchParams();
  const value = params.get("collection");
  const set = useCallback(
    (name: string | null) => {
      setParams(
        (current) => {
          const next = new URLSearchParams(current);
          if (name) {
            next.set("collection", name);
          } else {
            next.delete("collection");
          }
          return next;
        },
        { replace: true },
      );
    },
    [setParams],
  );
  return [value, set];
}
```

- [ ] **Step 5: Implement the shell components**

`web/src/components/CollectionSelect.tsx`:

```tsx
import { useQuery } from "@tanstack/react-query";
import { apiJson } from "../api/client";
import type { CollectionPage } from "../api/types";
import { useCollectionParam } from "../hooks/useCollectionParam";

export function CollectionSelect() {
  const [collection, setCollection] = useCollectionParam();
  const { data, isPending } = useQuery({
    queryKey: ["collections"],
    queryFn: () => apiJson<CollectionPage>("/collections?limit=500"),
  });
  const names = data?.items.map((c) => c.name) ?? [];
  return (
    <label className="shell-field">
      <span>Collection</span>
      <select
        value={collection ?? ""}
        onChange={(event) => setCollection(event.target.value || null)}
        aria-busy={isPending}
      >
        <option value="">{isPending ? "Loading…" : "Choose a collection"}</option>
        {names.map((name) => (
          <option key={name} value={name}>
            {name}
          </option>
        ))}
      </select>
    </label>
  );
}
```

`web/src/components/ThemeToggle.tsx`:

```tsx
import { useState } from "react";
import { readTheme, saveTheme, type ThemePreference } from "../lib/theme";

export function ThemeToggle() {
  const [theme, setTheme] = useState<ThemePreference>(readTheme);
  return (
    <label className="shell-field">
      <span>Theme</span>
      <select
        value={theme}
        onChange={(event) => {
          const next = event.target.value as ThemePreference;
          saveTheme(next);
          setTheme(next);
        }}
      >
        <option value="system">System</option>
        <option value="light">Light</option>
        <option value="dark">Dark</option>
      </select>
    </label>
  );
}
```

`web/src/components/ApiKeyPrompt.tsx`:

```tsx
import { useQueryClient } from "@tanstack/react-query";
import { useState, type FormEvent } from "react";
import { setApiKey } from "../lib/apiKey";

export function ApiKeyPrompt({ onSaved }: { onSaved: () => void }) {
  const client = useQueryClient();
  const [value, setValue] = useState("");
  const [error, setError] = useState<string | null>(null);

  function submit(event: FormEvent) {
    event.preventDefault();
    if (!value.trim()) {
      setError("Enter the API key for this server.");
      return;
    }
    setApiKey(value);
    onSaved();
    void client.invalidateQueries();
  }

  return (
    <form className="api-key-prompt" onSubmit={submit} aria-labelledby="api-key-title">
      <p id="api-key-title">This server requires an API key.</p>
      <label htmlFor="api-key">API key</label>
      <input
        id="api-key"
        type="password"
        autoComplete="off"
        value={value}
        aria-invalid={error ? true : undefined}
        aria-describedby={error ? "api-key-error" : "api-key-help"}
        onChange={(event) => {
          setValue(event.target.value);
          setError(null);
        }}
      />
      <span id="api-key-help" className="hint">
        Kept in this tab only and sent as X-API-Key.
      </span>
      {error && (
        <span id="api-key-error" role="alert" className="error">
          {error}
        </span>
      )}
      <button type="submit" className="primary">
        Save key
      </button>
    </form>
  );
}
```

`web/src/components/AppShell.tsx`:

```tsx
import { useEffect, useState } from "react";
import { NavLink, Outlet, useLocation } from "react-router";
import { onAuthRequired } from "../auth/authRequired";
import { ApiKeyPrompt } from "./ApiKeyPrompt";
import "./AppShell.css";
import { CollectionSelect } from "./CollectionSelect";
import { ThemeToggle } from "./ThemeToggle";

const NAV = [
  { to: "/collections", label: "Collections" },
  { to: "/playground", label: "Playground" },
  { to: "/ingestion", label: "Ingestion" },
  { to: "/system", label: "System" },
];

export function AppShell() {
  const location = useLocation();
  const [needsKey, setNeedsKey] = useState(false);
  useEffect(() => onAuthRequired(() => setNeedsKey(true)), []);

  return (
    <div className="shell">
      <header className="shell-bar">
        <span className="shell-brand">rag-engine</span>
        <nav aria-label="Main">
          <ul>
            {NAV.map((item) => (
              <li key={item.to}>
                <NavLink to={{ pathname: item.to, search: location.search }}>{item.label}</NavLink>
              </li>
            ))}
          </ul>
        </nav>
        <div className="shell-controls">
          <CollectionSelect />
          <ThemeToggle />
        </div>
      </header>
      {needsKey && <ApiKeyPrompt onSaved={() => setNeedsKey(false)} />}
      <main className="shell-main">
        <Outlet />
      </main>
    </div>
  );
}
```

`web/src/components/AppShell.css`:

```css
.shell-bar {
  display: flex;
  align-items: center;
  gap: var(--space-6);
  padding: var(--space-2) var(--space-4);
  background: var(--panel);
  border-bottom: 1px solid var(--border);
}

.shell-brand {
  font-weight: var(--weight-medium);
}

.shell-bar nav ul {
  display: flex;
  gap: var(--space-4);
  list-style: none;
  margin: 0;
  padding: 0;
}

.shell-bar nav a {
  color: var(--text-secondary);
  text-decoration: none;
  padding: var(--space-1) 0;
  border-bottom: 2px solid transparent;
}

.shell-bar nav a:hover {
  color: var(--text);
}

.shell-bar nav a[aria-current="page"] {
  color: var(--accent);
  border-bottom-color: var(--accent);
}

.shell-controls {
  display: flex;
  gap: var(--space-4);
  margin-left: auto;
}

.shell-field {
  display: flex;
  align-items: center;
  gap: var(--space-2);
  color: var(--text-secondary);
}

.shell-main {
  padding: var(--space-6) var(--space-4);
}

.api-key-prompt {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: var(--space-2) var(--space-3);
  margin: var(--space-4);
  padding: var(--space-3) var(--space-4);
  background: var(--surface);
  border: 1px solid var(--border-strong);
  border-radius: var(--radius-panel);
}

.api-key-prompt p {
  margin: 0;
  flex-basis: 100%;
}

.api-key-prompt .hint {
  color: var(--text-muted);
}

.api-key-prompt .error {
  color: var(--danger);
  flex-basis: 100%;
}

@media (max-width: 900px) {
  .shell-bar {
    flex-wrap: wrap;
  }

  .shell-controls {
    margin-left: 0;
  }
}
```

- [ ] **Step 6: Implement the placeholder pages and routes**

Each placeholder is replaced in plan 2. `web/src/pages/CollectionsPage.tsx`:

```tsx
export function CollectionsPage() {
  return <h1>Collections</h1>;
}
```

`web/src/pages/PlaygroundPage.tsx`:

```tsx
export function PlaygroundPage() {
  return <h1>Playground</h1>;
}
```

`web/src/pages/IngestionPage.tsx`:

```tsx
export function IngestionPage() {
  return <h1>Ingestion</h1>;
}
```

`web/src/pages/SystemPage.tsx`:

```tsx
export function SystemPage() {
  return <h1>System</h1>;
}
```

`web/src/pages/NotFoundPage.tsx`:

```tsx
import { Link } from "react-router";

export function NotFoundPage() {
  return (
    <>
      <h1>Page not found</h1>
      <p>
        This address doesn't match a console page. <Link to="/collections">Go to collections</Link>
      </p>
    </>
  );
}
```

`web/src/routes.tsx`:

```tsx
import { Navigate, type RouteObject } from "react-router";
import { AppShell } from "./components/AppShell";
import { CollectionsPage } from "./pages/CollectionsPage";
import { IngestionPage } from "./pages/IngestionPage";
import { NotFoundPage } from "./pages/NotFoundPage";
import { PlaygroundPage } from "./pages/PlaygroundPage";
import { SystemPage } from "./pages/SystemPage";

export const routes: RouteObject[] = [
  {
    path: "/",
    element: <AppShell />,
    children: [
      { index: true, element: <Navigate to="/collections" replace /> },
      { path: "collections", element: <CollectionsPage /> },
      { path: "playground", element: <PlaygroundPage /> },
      { path: "ingestion", element: <IngestionPage /> },
      { path: "system", element: <SystemPage /> },
      { path: "*", element: <NotFoundPage /> },
    ],
  },
];
```

- [ ] **Step 7: Wire the app**

Replace `web/src/App.tsx`:

```tsx
import { QueryClientProvider } from "@tanstack/react-query";
import { useState } from "react";
import { createBrowserRouter, RouterProvider } from "react-router";
import { createQueryClient } from "./api/queryClient";
import { routes } from "./routes";

const router = createBrowserRouter(routes, { basename: "/ui" });

export function App() {
  const [client] = useState(createQueryClient);
  return (
    <QueryClientProvider client={client}>
      <RouterProvider router={router} />
    </QueryClientProvider>
  );
}
```

Replace `web/src/App.test.tsx` (the shell tests now cover rendering; this test checks the browser router's base path):

```tsx
import { render, screen } from "@testing-library/react";
import { expect, test } from "vitest";
import { jsonResponse, mockFetch } from "./test/fetch";

test("the browser router serves the console under /ui", async () => {
  mockFetch(() => jsonResponse({ items: [], limit: 500, offset: 0, next_offset: null }));
  window.history.replaceState(null, "", "/ui/system");
  const { App } = await import("./App");
  render(<App />);
  expect(await screen.findByRole("heading", { name: "System" })).toBeInTheDocument();
  expect(screen.getByRole("link", { name: "Collections" })).toHaveAttribute(
    "href",
    "/ui/collections",
  );
});
```

- [ ] **Step 8: Run all web checks**

Run: `npm run lint && npm run typecheck && npm test`
Expected: all pass (shell: 6 tests).

- [ ] **Step 9: Check it in a browser**

Run `npm run build` in `web/`, then `uv run rag-engine serve` from the repository root, and open `http://127.0.0.1:8000/ui/`. Expected: the top bar with four links, the collection selector (listing any local collections), the theme selector switching light and dark; reloading `/ui/system` lands on System; no console errors or CSP reports. Stop the server.

- [ ] **Step 10: Commit**

```bash
git add web/src
git commit -m "Add the console shell with navigation, collection selector and key prompt"
```

---

### Task 12: CI, security checks and Dependabot

**Files:**
- Modify: `.github/workflows/ci.yml`, `.github/workflows/security.yml`, `.github/dependabot.yml`

- [ ] **Step 1: Add the web job to `.github/workflows/ci.yml`**

Add this job after `quality`:

```yaml
  web:
    name: Web console
    runs-on: ubuntu-latest
    defaults:
      run:
        working-directory: web
    steps:
      - uses: actions/checkout@3d3c42e5aac5ba805825da76410c181273ba90b1 # v7.0.1
      - uses: actions/setup-node@949feb2413d6458794dcd2491c4babbbce0c15c1 # v7.1.0
        with:
          node-version: "22"
          cache: npm
          cache-dependency-path: web/package-lock.json
      - run: npm ci
      - run: npm run lint
      - run: npm run typecheck
      - run: npm test
      - run: npm run build
```

- [ ] **Step 2: Build the console before the wheel in the `build` job**

Replace the `build` job's steps up to and including "Install the wheel into a clean environment" with:

```yaml
    steps:
      - uses: actions/checkout@3d3c42e5aac5ba805825da76410c181273ba90b1 # v7.0.1
      - uses: astral-sh/setup-uv@1db35dd8eee11c5894872e0b383ae6c406cf738d # v10.4.0
        with:
          python-version: "3.12"
      - uses: actions/setup-node@949feb2413d6458794dcd2491c4babbbce0c15c1 # v7.1.0
        with:
          node-version: "22"
          cache: npm
          cache-dependency-path: web/package-lock.json
      - name: Build the web console
        run: npm --prefix web ci && npm --prefix web run build
      - run: uv build
      - name: Check that the wheel contains the web console
        run: python3 scripts/check_wheel_ui.py dist/*.whl
      - name: Install the wheel into a clean environment
        run: |
          uv venv /tmp/wheel-env
          uv pip install --python /tmp/wheel-env "$(ls dist/*.whl)[all]"
          /tmp/wheel-env/bin/rag-engine --version
```

Keep the Docker image and Compose smoke steps that follow unchanged.

- [ ] **Step 3: Add `npm audit` to `.github/workflows/security.yml`**

Add after the `dependencies` job:

```yaml
  npm-audit:
    name: npm audit (web console)
    runs-on: ubuntu-latest
    steps:
      - uses: actions/checkout@3d3c42e5aac5ba805825da76410c181273ba90b1 # v7.0.1
      - uses: actions/setup-node@949feb2413d6458794dcd2491c4babbbce0c15c1 # v7.1.0
        with:
          node-version: "22"
      - run: npm audit --omit=dev --audit-level=high
        working-directory: web
```

- [ ] **Step 4: Add npm to `.github/dependabot.yml`**

Append:

```yaml
  - package-ecosystem: npm
    directory: /web
    schedule:
      interval: weekly
    open-pull-requests-limit: 5
    groups:
      web-dev-dependencies:
        dependency-type: development
```

- [ ] **Step 5: Validate and commit**

Run: `uv run --with pyyaml python -c "import yaml,sys; [yaml.safe_load(open(f)) for f in sys.argv[1:]]; print('ok')" .github/workflows/ci.yml .github/workflows/security.yml .github/dependabot.yml`
Expected: `ok`.

```bash
git add .github
git commit -m "Test and build the web console in CI and audit its dependencies"
```

---

### Task 13: Docker image and Compose smoke test

**Files:**
- Modify: `Dockerfile`, `.dockerignore`, `scripts/compose_smoke.sh`

- [ ] **Step 1: Add a Node build stage to the `Dockerfile`**

Insert before `FROM python:3.12-slim AS build`:

```dockerfile
FROM node:22-slim AS web
WORKDIR /app/web
COPY web/package.json web/package-lock.json ./
RUN npm ci
COPY web ./
# Writes /app/src/rag_engine/api/ui_static (vite.config.ts outDir).
RUN npm run build

```

In the `build` stage, after `COPY src ./src`, add:

```dockerfile
COPY --from=web /app/src/rag_engine/api/ui_static ./src/rag_engine/api/ui_static
```

- [ ] **Step 2: Keep local build output out of the Docker context**

Append to `.dockerignore`:

```
web/node_modules
src/rag_engine/api/ui_static
```

- [ ] **Step 3: Check `/ui` in the Compose smoke test**

In `scripts/compose_smoke.sh`, after the "health and readiness" step, add:

```bash
step "web console is served"
BASE="${API%/api/v1}"
expect_status 200 "$(curl -s -o /dev/null -w '%{http_code}' "$BASE/ui/")" "web console"
curl -s "$BASE/ui/" | grep -q '<div id="root">' || fail "/ui/ is not the built console page"
curl -sI "$BASE/ui/" | grep -qi "content-security-policy" || fail "/ui/ has no CSP header"
```

- [ ] **Step 4: Run it**

Run from the repository root (Docker Desktop running; leave other projects' containers alone):

```bash
docker compose up --detach --build --wait
scripts/compose_smoke.sh
docker compose down
```

Expected: the smoke test ends with `Compose smoke test passed.` and includes the new step.

- [ ] **Step 5: Commit**

```bash
git add Dockerfile .dockerignore scripts/compose_smoke.sh
git commit -m "Build the web console into the Docker image and smoke-test /ui"
```

---

### Task 14: Documentation

**Files:**
- Modify: `docs/guides/configuration.md:67`, `docs/api/rest.md`, `CONTRIBUTING.md`, `CHANGELOG.md`, `docs/superpowers/specs/2026-12-01-web-console-design.md`

- [ ] **Step 1: Configuration reference**

In `docs/guides/configuration.md`, in the `api` row, append `` `ui_enabled` (`true`) `` to the list of keys, after `max_upload_files` (32).

- [ ] **Step 2: REST API reference**

In `docs/api/rest.md`, after the endpoints table and before "There is no evaluation endpoint yet", add:

```markdown
The web console is served at `/ui/` when it is built into the package (`api.ui_enabled`,
default `true`). Its pages load without an API key and send a strict Content-Security-Policy;
the console then calls the endpoints above with the key the user enters.
```

- [ ] **Step 3: Contributing guide**

In `CONTRIBUTING.md`, at the end of "Development setup", add:

````markdown
### Web console

Requirements: Node.js 22+. From `web/`:

```bash
npm ci                 # install exact versions from package-lock.json
npm run dev            # dev server on http://localhost:5173/ui/, proxies /api to 127.0.0.1:8000
npm run lint           # ESLint
npm run typecheck      # tsc --noEmit
npm test               # Vitest
npm run build          # writes src/rag_engine/api/ui_static/, served by `rag-engine serve` at /ui/
```

Run `uv run rag-engine serve` in another terminal while using the dev server.
````

- [ ] **Step 4: Changelog**

In `CHANGELOG.md`, under `## [Unreleased]`, add:

```markdown
### Added

- Web console foundation served at `/ui/` (setting `api.ui_enabled`): a React application in
  `web/` with navigation, collection selection, theme switching and an API key prompt, packaged
  into the wheel and the Docker image. The screens follow in a later change.

### Changed

- Ingestion, streaming queries, document reads and deletes, and the embedding compatibility
  check confirm that a collection exists without counting its documents and chunks. At 99,000
  chunks a lookup took <counts> ms with counts and <no counts> ms without.
```

Replace `<counts>` and `<no counts>` with the `get_collection, counts` and `require_collection` numbers from Task 2.

- [ ] **Step 5: Correct the spec**

In `docs/superpowers/specs/2026-12-01-web-console-design.md`:

1. In "Data flow", replace the sentence "A 404 while polling means the server restarted (jobs live in memory) and is shown as "Job expired"." with: "Jobs are stored in SQLite and survive restarts, but a job interrupted by a restart stays `running`; when a running job's `updated_at` is more than 60 seconds old, the UI shows it as "Stalled (the server may have restarted)"."
2. In "Risks", replace the "In-memory ingestion jobs" bullet with: "**Interrupted ingestion jobs:** a server restart leaves a running job's status at `running`; the UI flags it as stalled, and the server behaviour is unchanged in v1."
3. In the colour token table, change `--text-muted` to `#6F6862` / `#948E86`, `--success` light to `#13733A` and `--warning` light to `#A3480A`, and add rows `--control-border` (`#8C857B` / `#7A7369`, input borders, 3:1 against surfaces) and `--on-accent` (`#FFFFFF` / `#0F172A`, text on accent fills). Add a sentence under the table: "These values replace the first draft's, which failed AA on the panel colour."

- [ ] **Step 6: Commit**

```bash
git add docs CONTRIBUTING.md CHANGELOG.md
git commit -m "Document the web console foundation"
```

---

### Task 15: Final verification

- [ ] **Step 1: Run every check from a clean build**

```bash
uv run ruff check src tests scripts && uv run ruff format --check src tests scripts && uv run mypy
uv run pytest -q
npm --prefix web ci && npm --prefix web run lint && npm --prefix web run typecheck && npm --prefix web test && npm --prefix web run build
uv build && python scripts/check_wheel_ui.py dist/*.whl
```

Expected: every command succeeds.

- [ ] **Step 2: Push and watch CI**

Push the branch only when the user asks. Then confirm that the `Web console`, `Build and install` and `npm audit` jobs pass along with the existing ones.

---

## Plan 2 (written after this plan lands)

Plan 2 builds on the code above and covers the remaining spec sections: the Collections, Documents and Document screens; Ingestion with polling and the stalled-job rule; the Playground with streaming, citations, the Evidence highlight and gutter, the Trace pane and query history; the System screen; the error-handling rules for 429 and 503; Radix primitives where the screens need them; and the Playwright end-to-end flow in CI. It is written once this plan is merged, against the real shell, client and helpers.
