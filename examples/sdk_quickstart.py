"""Index the sample documents on a running server, ask a question and stream an answer.

rag-engine serve            # in another terminal
python examples/sdk_quickstart.py
"""

from __future__ import annotations

from pathlib import Path

from rag_engine.client import ApiError, Client

SAMPLES = Path(__file__).parent / "sample-docs"


def main() -> None:
    with Client() as rag:
        try:
            rag.collections.create("quickstart")
        except ApiError as error:
            if error.code != "conflict":
                raise
        files = sorted(p for p in SAMPLES.iterdir() if p.is_file())
        job = rag.ingestion.upload("quickstart", files, wait=True)
        print(f"ingested {job.processed} of {job.total} files")

        result = rag.retrieve("What does ECONNRESET mean?", "quickstart", top_k=3)
        for hit in result.hits:
            print(f"{hit.rank}. {hit.chunk.metadata.document_title} ({hit.score:.3f})")

        if rag.models().generation is None:
            print("no generation model is configured; skipping the answer")
            return
        with rag.query_stream("What does ECONNRESET mean?", "quickstart") as stream:
            for event in stream:
                if event.type == "delta":
                    print(event.data, end="", flush=True)
        print()


if __name__ == "__main__":
    main()
