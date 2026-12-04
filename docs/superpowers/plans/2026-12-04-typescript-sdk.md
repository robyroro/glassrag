# TypeScript SDK — plan

Spec: `docs/superpowers/specs/2026-12-04-typescript-sdk-design.md`.

1. `sdk/typescript`: `package.json` (ESM, no runtime dependencies), `tsconfig.json`,
   `tsconfig.build.json`, `vitest.config.ts`.
2. `src/types.ts` (server models and request options), `src/errors.ts`, `src/sse.ts`,
   `src/client.ts` (transport, retries, timeouts, namespaces, streaming), `src/index.ts`.
3. Unit tests with a fake `fetch`; an integration test that runs when `RAG_ENGINE_URL` is set.
4. Server: CORS allows `PATCH` and `PUT` and exposes `X-Request-ID` and `Retry-After`; test.
5. Pytest: every OpenAPI path below `/api/v1` appears in `src/client.ts`.
6. CI job (typecheck, unit tests, build, integration test against `serve_console.py`).
7. Docs: `docs/guides/typescript-sdk.md`, README, CHANGELOG, ROADMAP.
