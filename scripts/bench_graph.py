"""Measure graph expansion upkeep: build, query cost, writes and writes by another process.

    uv run python scripts/bench_graph.py benchmarks/datasets/musique --split dev

Builds a collection from a BEIR-style corpus (one document per passage, hashing embeddings, sparse
retrieval, since only the graph is timed), then reports:

- the first build of the entity graph and its traced memory;
- the graph stage's latency per query, next to the same query without graph expansion;
- ``--writes`` one-document writes, each followed by a graph query: the graph is updated in
  place, so these queries should never rebuild (before, each one rebuilt the whole graph);
- whether, after the writes, every checked query returns the same hits as with a graph built
  from scratch;
- a write by another process (a second store on the same SQLite file): the next query is served
  from the previous graph, reported stale, while a rebuild runs in the background.
"""

from __future__ import annotations

import argparse
import json
import platform
import statistics
import tempfile
import time
import tracemalloc
from pathlib import Path
from typing import Any

from rag_engine import RAGEngine
from rag_engine.embeddings.providers import HashingEmbedder
from rag_engine.engine import IngestionSource
from rag_engine.evaluation.datasets import load_beir
from rag_engine.evaluation.runner import _IsolatedSettings
from rag_engine.retrieval.graph import EntityGraph, GraphIndexCache
from rag_engine.storage.sqlite import SQLiteStore
from rag_engine.storage.vectors import InMemoryVectorStore

COLLECTION = "bench"


def percentile(values: list[float], q: float) -> float:
    ordered = sorted(values)
    return ordered[min(len(ordered) - 1, round(q * (len(ordered) - 1)))]


def ms(start: float) -> float:
    return (time.perf_counter() - start) * 1000.0


def graph_stage_ms(result: Any) -> float:
    stage = result.trace.stage("graph")
    if stage is None:
        raise RuntimeError("graph expansion did not run")
    return float(stage.latency_ms)


def run(
    dataset_path: Path, split: str, workdir: Path, *, queries: int, writes: int
) -> dict[str, Any]:
    dataset = load_beir(dataset_path, split)
    settings = _IsolatedSettings(
        data_dir=workdir,
        embedding={"provider": "hashing", "dimension": 64},
        vector_store={"provider": "memory"},
        chunking={"strategy": "recursive", "max_tokens": 256, "overlap_tokens": 32},
        retrieval={"mode": "sparse", "top_k": 10, "graph": {"enabled": True}},
    )
    settings.data_dir.mkdir(parents=True, exist_ok=True)
    builds = 0
    run_build = GraphIndexCache._run

    def counting_run(self: GraphIndexCache, collection: str, build: Any) -> None:
        nonlocal builds
        builds += 1
        run_build(self, collection, build)

    GraphIndexCache._run = counting_run  # type: ignore[method-assign]
    with RAGEngine(
        settings,
        store=SQLiteStore(settings.sqlite_path),
        vectors=InMemoryVectorStore(),
        embedder=HashingEmbedder(64),
    ) as engine:
        engine.create_collection(COLLECTION)
        start = time.perf_counter()
        engine.ingest_sources(
            COLLECTION,
            (
                IngestionSource(
                    data=(doc.text or doc.title).encode(),
                    filename=f"{doc.id}.txt",
                    source_key=doc.id,
                    title=doc.title or doc.id,
                )
                for doc in dataset.corpus
            ),
            total=len(dataset.corpus),
        )
        ingest_seconds = time.perf_counter() - start
        texts = [q.text for q in dataset.queries[:queries]]
        engine.retrieve(texts[0], COLLECTION, graph=False)  # BM25 index built outside the timing

        first = engine.retrieve(texts[0], COLLECTION)
        detail = first.trace.stage("graph").detail  # type: ignore[union-attr]
        rows = list(engine.graph_cache._rows(COLLECTION))
        tracemalloc.start()  # a second graph, only to measure its memory (tracing slows it)
        traced = EntityGraph(rows, revision=0)
        graph_memory_mb = tracemalloc.get_traced_memory()[0] / 1024**2
        tracemalloc.stop()
        del traced, rows

        with_graph: list[float] = []
        without_graph: list[float] = []
        stage: list[float] = []
        for text in texts:
            t0 = time.perf_counter()
            engine.retrieve(text, COLLECTION, graph=False)
            without_graph.append(ms(t0))
            t0 = time.perf_counter()
            result = engine.retrieve(text, COLLECTION)
            with_graph.append(ms(t0))
            stage.append(graph_stage_ms(result))

        builds_before_writes = builds
        write_ms: list[float] = []
        after_write_ms: list[float] = []
        for i, doc in enumerate(dataset.corpus[:writes]):
            t0 = time.perf_counter()
            if i % 4 == 3:  # every fourth write deletes a document
                engine.delete_document(COLLECTION, engine.list_documents(COLLECTION, 1, i)[0].id)
            else:
                engine.ingest_sources(
                    COLLECTION,
                    [
                        IngestionSource(
                            data=f"{doc.text or doc.title} (copy {i})".encode(),
                            filename=f"{doc.id}-copy{i}.txt",
                            source_key=f"{doc.id}-copy{i}",
                            title=doc.title or doc.id,
                        )
                    ],
                )
            write_ms.append(ms(t0))
            t0 = time.perf_counter()
            result = engine.retrieve(texts[i % len(texts)], COLLECTION)
            after_write_ms.append(graph_stage_ms(result))
        builds_during_writes = builds - builds_before_writes

        # The same queries with a graph built from scratch: identical hits and scores?
        live = engine.graph_cache
        live_hits = [
            [(h.chunk.id, h.score) for h in engine.retrieve(t, COLLECTION).hits] for t in texts
        ]
        engine.graph_cache = GraphIndexCache(engine.store)
        fresh_hits = [
            [(h.chunk.id, h.score) for h in engine.retrieve(t, COLLECTION).hits] for t in texts
        ]
        engine.graph_cache = live
        identical = sum(a == b for a, b in zip(live_hits, fresh_hits, strict=True))

        # Another process deletes a document: the next query is served stale, without waiting.
        other = SQLiteStore(settings.sqlite_path)
        other.delete_document(COLLECTION, engine.list_documents(COLLECTION, 1, 0)[0].id)
        other.close()
        engine.retrieve(texts[1], COLLECTION, graph=False)  # BM25 rebuilds here, outside the timing
        t0 = time.perf_counter()
        stale = engine.retrieve(texts[1], COLLECTION).trace.stage("graph")
        stale_query_ms = ms(t0)
        t0 = time.perf_counter()
        if not engine.graph_cache.wait(600):
            raise RuntimeError("the rebuild did not finish")
        rebuild_wait_ms = ms(t0)
        after = engine.retrieve(texts[1], COLLECTION).trace.stage("graph")

        return {
            "documents": len(dataset.corpus),
            "chunks": detail["graph_chunks"],
            "entities": detail["graph_entities"],
            "ingest_seconds": round(ingest_seconds, 1),
            "first_build_ms": detail["build_ms"],
            "graph_traced_mb": round(graph_memory_mb, 1),
            "queries": len(texts),
            "query_p50_ms_without_graph": round(statistics.median(without_graph), 2),
            "query_p50_ms_with_graph": round(statistics.median(with_graph), 2),
            "graph_stage_p50_ms": round(statistics.median(stage), 2),
            "graph_stage_p95_ms": round(percentile(stage, 0.95), 2),
            "writes": len(write_ms),
            "write_p50_ms": round(statistics.median(write_ms), 2) if write_ms else None,
            "graph_stage_after_write_p50_ms": round(statistics.median(after_write_ms), 2),
            "graph_stage_after_write_p95_ms": round(percentile(after_write_ms, 0.95), 2),
            "graph_stage_after_write_max_ms": round(max(after_write_ms), 2),
            "builds_during_writes": builds_during_writes,
            "identical_to_fresh_graph": identical,
            "foreign_write_query_ms": round(stale_query_ms, 2),
            "foreign_write_query_stale": stale.detail["stale"] if stale else None,
            "foreign_write_rebuild_wait_ms": round(rebuild_wait_ms, 1),
            "after_rebuild_stale": after.detail["stale"] if after else None,
            "total_builds": builds,
        }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("dataset", type=Path)
    parser.add_argument("--split", default="test")
    parser.add_argument("--queries", type=int, default=300)
    parser.add_argument("--writes", type=int, default=200, help="one-document writes")
    parser.add_argument("--json", type=Path, help="also write results to this file")
    args = parser.parse_args()
    with tempfile.TemporaryDirectory(prefix="bench-graph-") as tmp:
        result = run(args.dataset, args.split, Path(tmp), queries=args.queries, writes=args.writes)
    print(json.dumps(result, indent=2), flush=True)
    if args.json:
        payload = {
            "machine": {"python": platform.python_version(), "platform": platform.platform()},
            "results": [result],
        }
        args.json.write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")


if __name__ == "__main__":
    main()
