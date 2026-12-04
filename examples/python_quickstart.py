"""Minimal end-to-end use of the Python API.

Run from the repository root:

    uv run python examples/python_quickstart.py

Retrieval works with the default local models. Answer generation runs only if a generation
provider is configured (for example RAG_ENGINE_GENERATION__PROVIDER=ollama and
RAG_ENGINE_GENERATION__MODEL=qwen2.5:3b).
"""

from __future__ import annotations

from pathlib import Path

from rag_engine import RAGEngine, load_settings

SAMPLES = Path(__file__).parent / "sample-docs"


def main() -> None:
    with RAGEngine.from_settings(load_settings()) as engine:
        engine.create_collection("examples", exist_ok=True)
        report = engine.ingest_path("examples", SAMPLES, metadata={"source": "examples"})
        print(f"ingested {len(report.items)} files ({report.failed} failed)")

        result = engine.retrieve(
            "Which HTTP methods are idempotent?", collection="examples", top_k=3
        )
        for hit in result.hits:
            location = hit.chunk.metadata.location
            print(
                f"#{hit.rank} {hit.score_kind}={hit.score:.4f} "
                f"{hit.chunk.metadata.document_title} {location.label or ''}".rstrip()
            )
        for stage in result.trace.stages:
            print(
                f"  {stage.name:<17} {stage.latency_ms:8.2f} ms  {len(stage.candidates)} candidates"
            )

        if engine.generator is None:
            print("no generation provider configured; skipping answer generation")
            return
        answer = engine.query("Which port does PostgreSQL use by default?", collection="examples")
        print(f"\n{answer.text}\nstatus: {answer.status.value}")
        for citation in answer.citations:
            print(f"[{citation.marker}] {citation.document_title}: {citation.excerpt}")


if __name__ == "__main__":
    main()
