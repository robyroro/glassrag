# Contributing

Thank you for considering a contribution. This project values small, well-tested changes with
clear motivation.

## Development setup

Requirements: Python 3.12+, [uv](https://docs.astral.sh/uv/).

```bash
uv sync                          # project, all extras and dev tools in .venv
uv run pytest                    # offline test suite (no downloads, no services)
uv run ruff check src tests      # lint
uv run ruff format src tests     # format
uv run mypy                      # strict type checking of src/
```

`make check` runs lint, type checking and tests if you have `make`.

Optional suites that need real models or services are skipped by default:

```bash
uv run pytest -m models          # downloads about 150 MB of ONNX models on first run
uv run pytest -m ollama          # needs `ollama serve` and `ollama pull qwen2.5:3b`
```

### Web console

Requirements: Node.js 22.22+. From `web/`:

```bash
npm ci                 # install exact versions from package-lock.json
npm run dev            # dev server on http://localhost:5173/ui/, proxies /api to 127.0.0.1:8000
npm run lint           # ESLint
npm run typecheck      # tsc --noEmit
npm test               # Vitest
npm run build          # writes src/rag_engine/api/ui_static/, served by `rag-engine serve` at /ui/
npx playwright install chromium   # once: the browser for end-to-end tests (~150 MB)
npm run e2e            # end-to-end tests against the build; run `npm run build` first
```

`npm run e2e` starts `tests/e2e/serve_console.py` (offline test models) through `uv run`. Without
`uv`, set `E2E_SERVER_COMMAND` to another way of running that script. To use an installed browser
instead of Playwright's download, set `E2E_BROWSER_CHANNEL` (for example `msedge` or `chrome`).

Run `uv run rag-engine serve` in another terminal while using the dev server.

## Making changes

1. Open an issue first for anything larger than a bug fix, so we can agree on the approach.
2. Keep pull requests focused. Include tests that fail without your change.
3. If a change can affect retrieval or answer quality, run the relevant benchmark and include the
   report directory (or its `summary.md`) in the pull request. Never edit measured numbers.
4. Update documentation for user-visible behaviour. Mark anything unfinished as planned.
5. Write commit messages that describe the change in plain language, e.g. "Handle empty CSV
   headers" or "Cache BM25 collection statistics".

## Code guidelines

- Core logic depends on the protocols in `rag_engine/core/protocols.py`, not on concrete
  adapters. New providers go in their own module and are wired in `factory.py`.
- Treat all document content, queries and model output as untrusted.
- No new dependency without a clear need; prefer the standard library for small tasks. Check the
  license (permissive licenses only for runtime dependencies).
- Comments explain *why*; avoid restating the code.
- Do not add network calls, telemetry or LLM calls to default code paths.

## Reporting security issues

Do not open public issues for vulnerabilities; see [SECURITY.md](SECURITY.md).

## License

By contributing you agree that your contributions are licensed under the Apache License 2.0.
