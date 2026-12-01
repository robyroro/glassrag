# Web console design (v0.2.0, first deliverable)

Date: 2026-12-01. Status: approved design, not implemented.

## Purpose

A browser console for the person who runs rag-engine: a developer or operator who loads documents,
tries queries and needs to see why a result came back. It is a working tool, not an end-user chat
page. It sits on top of the existing REST API and adds no capability the API does not have.

Success means an operator can, without the CLI: create a collection, upload documents and see
which were rejected and why, run a retrieval or answer query, follow each citation to the exact
passage, read the per-stage trace, and check models and store health.

## Scope

In v1:

1. Collections: list with counts, create, delete.
2. Documents of a collection, and one document with its chunks and provenance.
3. Ingestion: upload with job progress and per-file results.
4. Playground: retrieval and answer queries, streaming answers, citations, evidence and trace.
5. System: configured models, readiness checks, per-route request metrics.

Out of v1: editing configuration from the UI, a benchmark screen (no evaluation endpoint exists),
user accounts (API keys stay the only authentication), translations (English only, like the rest
of the project), and a phone layout (the layout narrows acceptably, but the target is desktop).

## Architecture

- **Code location:** a new `web/` directory at the repository root, a Vite + React + TypeScript
  single-page application. The npm lockfile (`web/package-lock.json`) is committed.
- **Build output:** `npm run build` writes static files to `src/rag_engine/api/ui_static/`. The
  directory is git-ignored and included in the wheel through Hatch's `artifacts` setting, so a
  wheel built after the UI build contains it and a source checkout without it still works.
- **Serving:** FastAPI mounts the files at `/ui`. Unknown paths under `/ui/` return `index.html`
  so deep links work. `/` is not changed.
- **Setting:** `api.ui_enabled` (default `true`). The UI is mounted only when it is enabled and
  `ui_static/index.html` exists; otherwise `/ui` returns 404 and a log line says why.
- **API use:** the UI calls only the public API under `/api/v1`, from the same origin, so CORS
  settings do not change.
- **Docker:** a Node build stage produces the static files; the final image contains no Node.
- **Development:** the Vite dev server proxies `/api` to `http://127.0.0.1:8000`.

### Libraries

| Need | Choice | License |
|---|---|---|
| Routing | React Router | MIT |
| Server state, caching, polling | TanStack Query | MIT |
| Accessible primitives (dialog, tabs, popover, select) | Radix UI | MIT |
| Icons (outline) | lucide-react | ISC |
| Fonts, self-hosted | IBM Plex Sans, JetBrains Mono | OFL-1.1 |
| Unit and component tests | Vitest, Testing Library, axe-core | MIT, MPL-2.0 |
| End-to-end tests | Playwright | Apache-2.0 |

Styling is plain CSS with custom properties (design tokens below); no Tailwind. Fonts are bundled
and never loaded from a third-party CDN, so the console works offline.

### Security

- Pages under `/ui` get a strict Content-Security-Policy: `default-src 'self'; script-src 'self';
  style-src 'self'; img-src 'self' data:; connect-src 'self'; frame-ancestors 'none';
  base-uri 'none'; form-action 'self'`. No inline scripts or styles in the built page.
- Document text, excerpts and generated answers are rendered as text only. The code never uses
  `dangerouslySetInnerHTML`; an ESLint rule forbids it.
- The API key is typed into the UI, kept in `sessionStorage` (cleared when the tab closes) and
  sent as `X-API-Key`. It is never written to `localStorage`, URLs or logs.

## Screens

Navigation is a top bar: Collections, Playground, Ingestion, System. A collection selector on the
right of the bar sets the active collection, which is kept in the URL (`?collection=scifact`) so
links can be shared.

1. **Collections** (`/ui/collections`): table of name, embedding model, dimension, documents,
   chunks, created. "Create collection" is an inline form. "Delete" asks the user to type the
   collection name, because deletion removes all indexed data and cannot be undone.
2. **Documents** (`/ui/collections/:name`): paginated table of title, type, version, chunks,
   size, updated. A row opens the document.
3. **Document** (`/ui/collections/:name/documents/:id`): metadata, then the chunk list with page
   range, heading path, character offsets and token count. "Delete document" with confirmation.
4. **Ingestion** (`/ui/ingestion`): drag-and-drop zone that states the limits
   (`ingestion.max_upload_files`, `max_upload_bytes`). After upload, the job shows a progress bar
   from `processed / total`, then a per-file table: accepted, duplicate (with the original's ID)
   or rejected (with `error_code` and message).
5. **Playground** (`/ui/playground`):
   - Query bar: question, retrieval or answer, `mode` (bm25, dense, hybrid), `top_k`, rerank, and
     a collapsed "Advanced" group (`candidate_k`, metadata filters, `budget_tokens`,
     `temperature`). Ctrl+Enter runs.
   - Three panes. **Answer**: the streamed answer with `[n]` markers rendered as buttons; in
     retrieval mode this pane lists the hits instead. **Evidence**: the selected chunk with the
     citation excerpt highlighted inside the chunk text, plus source, page, retrieval score and
     `lexical_support`. **Trace**: one row per stage with latency, candidate count and score
     kind, the warnings, and below it the candidates dropped during context assembly and why.
   - The last 20 queries are kept in `localStorage` (query and parameters only, never answers or
     the API key) and can be re-run.
6. **System** (`/ui/system`): embedding, reranker and generation models from `/models`; readiness
   checks from `/health/ready`; per-route count, p50 and p95 from `/metrics`.

Shared states: skeletons while loading (no spinners over content); empty states that say what to
do next ("Upload documents to start querying" with a link to Ingestion); errors shown next to
the control or pane that caused them.

## Data flow

- One client module, `web/src/api/client.ts`, adds `X-API-Key` and a generated `X-Request-ID`,
  and turns the API's error envelope into an `ApiError` with `status`, `code`, `message` and
  `requestId`.
- Collections, documents, chunks and system data are TanStack Query queries, invalidated after
  every write (create, delete, ingestion finished).
- Ingestion: `POST /api/v1/ingestion` without `wait` returns the job; the UI polls
  `GET /api/v1/ingestion/{job_id}` every second until the status is final. Jobs are stored in
  SQLite and survive restarts, but a job interrupted by a restart stays `running`; when a running
  job's `updated_at` is more than 60 seconds old, the UI shows it as "Stalled (the server may
  have restarted)".
- Streaming answers use `fetch` and read the SSE stream, because `EventSource` cannot send headers
  or POST. Events fill the panes as they arrive: `retrieval` → Trace, `context` → Evidence,
  `delta` → Answer, `answer` → final citations, `error` → inline error. "Stop" aborts the request.
- Citation highlighting: find the citation `excerpt` in the chunk text (exact, then
  whitespace-normalized); if it is not found, show the chunk without a highlight and say so.

## Backend changes

1. **Mount the UI:** static mount at `/ui` with the SPA fallback, the CSP header on those
   responses, and the `api.ui_enabled` setting with its documentation.
2. **Stop counting on every call:** `get_collection()` runs two `COUNT(*)` subqueries
   (`storage/sqlite.py`), and the ingestion and query endpoints call it only to check that the
   collection exists. Add an existence check that does not count and use it on those paths;
   counts stay on `GET /collections` and `GET /collections/{name}`, where the UI shows them.
   Measure both at about 99k chunks before and after, and record the numbers.
3. No other API change in v1. The trace, `stage_scores`, citations with `excerpt` and
   `lexical_support`, dropped context candidates and job progress already exist.

## Visual system

Direction: a light "lab notebook" console, with a dark theme that follows the operating system
and can be switched manually. The world contributes type, palette, density and one signature
move; navigation and controls are standard web components.

### Colour tokens

| Token | Light | Dark | Use |
|---|---|---|---|
| `--page` | `#FAF8F3` | `#1A1815` | Page background |
| `--surface` | `#FFFFFF` | `#24211C` | Tables, cards, inputs |
| `--panel` | `#F1EDE3` | `#1F1C18` | Second neutral layer: top bar, side areas |
| `--border` | `#E7E2D6` | `#3A352E` | Hairlines |
| `--border-strong` | `#D6D0C2` | `#4A443B` | Emphasized dividers, hover |
| `--text` | `#1C1917` | `#F5F3EE` | Body text |
| `--text-secondary` | `#57534E` | `#A8A29E` | Supporting text |
| `--text-muted` | `#6F6862` | `#948E86` | Captions, placeholders |
| `--accent` | `#1D4ED8` | `#60A5FA` | Primary action, focus, selection, citations |
| `--cite-bg` | `#DBEAFE` | `#1E3A5F` | Highlighted evidence passage |
| `--success` | `#13733A` | `#4ADE80` | State only |
| `--warning` | `#A3480A` | `#FBBF24` | State only |
| `--danger` | `#B91C1C` | `#F87171` | State only |
| `--control-border` | `#8C857B` | `#7A7369` | Input borders, 3:1 against surfaces |
| `--on-accent` | `#FFFFFF` | `#0F172A` | Text on accent fills |

These values replace the first draft's, which failed AA on the panel colour.

Every text and control pairing must reach WCAG AA (4.5:1 for text, 3:1 for large text and UI
components); a unit test computes the ratios from the token file. A value that fails is adjusted
in the token file, not overridden in a component.

### Type, spacing, motion

- IBM Plex Sans for all interface text. Scale (px / weight): 20/500 page titles, 16/500 pane
  titles, 15/400 answer prose (line-height 1.6, at most 70 characters per line), 14/400 base UI
  text, 12/400 captions.
- JetBrains Mono at 12px with tabular figures for IDs, scores, latencies and offsets only.
- 4px spacing grid; radius 6px on controls and 8px on panels; no decorative shadows.
- Transitions 150–200 ms, only for state changes; `prefers-reduced-motion` turns them off.
- Keyboard: every action is reachable with a visible focus ring. Playground shortcuts: Ctrl+Enter
  runs, `/` focuses the query, `[` and `]` move between citations.

### Signature move

A citation marker `[n]` in the answer is linked to its passage: selecting it highlights the
excerpt inside the chunk in the Evidence pane, and a narrow gutter beside the chunk marks where
the passage sits within it. Hovering a marker previews the same highlight.

## Error handling

- API errors appear next to what caused them, with the server's message and a copyable
  `request_id`.
- 401/403 open an inline API key field ("This server requires an API key").
- 429 shows "Rate limited, retry in a moment".
- 503 `configuration_error` on an answer query offers to run the same query in retrieval mode.
- Network loss shows a "Can't reach the server" banner. Reads retry automatically with backoff;
  writes (upload, delete, create) are never retried automatically.
- A stream that ends with `error` or a dropped connection keeps the text received so far and marks
  the answer "Incomplete".
- In ingestion, rejected and duplicate files never stop the rest of the job.

## Testing

1. **Unit (Vitest):** API client error mapping; SSE parser (events split across chunks, `error`
   mid-stream, abort); excerpt highlighting (exact match, whitespace differences, no match,
   repeated text); token contrast ratios.
2. **Component (Vitest + Testing Library):** every screen in loading, empty, error and loaded
   states, with an axe-core check that fails on any violation.
3. **End-to-end (Playwright, Chromium):** a real rag-engine server with test settings
   (deterministic embeddings, no model downloads), a fake streaming generator and the bundled
   smoke corpus. Flow: create collection → upload documents → retrieval query → answer query →
   select a citation and check the highlighted passage.
4. **Python (pytest):** `/ui` mount, SPA fallback, CSP header, `ui_enabled` with and without
   static files, and the existence check without counts.
5. **CI:** a new `web` job (ESLint, `tsc --noEmit`, Vitest, build, Playwright). The Python build
   job builds the UI first so the wheel contains it; the Compose smoke test checks that `/ui`
   returns the page. Dependabot gains an `npm` entry for `web/`, and the Security workflow runs
   `npm audit --omit=dev --audit-level=high`.

## Risks

- **Toolchain weight:** Node becomes a build dependency of the wheel and the image. Mitigation:
  the Python package works without the UI, and only release builds and Docker need Node.
- **Stale UI build:** a wheel built without running the UI build silently has no console.
  Mitigation: the CI build job fails if `ui_static/index.html` is missing from the wheel.
- **Interrupted ingestion jobs:** a server restart leaves a running job's status at `running`;
  the UI flags it as stalled, and the server behaviour is unchanged in v1.
