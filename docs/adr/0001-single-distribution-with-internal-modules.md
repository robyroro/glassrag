# ADR 0001: One Python distribution with internal module boundaries

- Status: accepted
- Date: 2026-11-29

## Context

The initial plan sketched a monorepo with separate packages (`packages/core`, `packages/retrieval`,
`packages/storage`, ...) and apps (`apps/api`, `apps/cli`, `apps/web`). Separate distributions add
versioning, release and dependency-resolution work for every boundary, and at this stage no
external user consumes a single piece independently.

## Decision

Ship one distribution, `rag-engine`, with subpackages per responsibility under
`src/rag_engine/`. Heavy or optional integrations are opt-in extras: `fastembed`, `qdrant`,
`server`, `all`. The engine depends only on protocols in `core/protocols.py`; concrete adapters
are constructed in `factory.py`. The future web interface will live in `apps/web/` as a separate
TypeScript project because it has a different toolchain.

## Consequences

- One version number and one lockfile; simple installation (`pip install "rag-engine[all]"`).
- The core can be imported without the API server, CLI dependencies are small, and model
  libraries are only required when configured.
- Boundaries are enforced by convention and review rather than packaging. If a component gains
  independent users (for example the evaluation runner), it can be split out later because it
  already depends only on core protocols.
