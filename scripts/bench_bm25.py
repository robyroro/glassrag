"""Measure BM25 query latency: cached in-memory index vs. per-query SQL aggregation.

    uv run python scripts/bench_bm25.py benchmarks/datasets/scifact --replicas 1 4 13

Each replica count builds a fresh collection from the BEIR corpus repeated that many times. Each
copy gets a unique suffix token so deduplication does not drop it, and the vocabulary and posting
lists grow with the corpus, as in a real collection with more documents. Embeddings use the
hashing embedder because only the sparse retriever is timed. For every query both implementations
return the top ``--limit`` chunks; the script reports latency, index build cost and whether the
two rankings are identical. Results go to stdout as a table and, with ``--json``, to a file.
"""

from __future__ import annotations

import argparse
import json
import platform
import statistics
import tempfile
import time
from collections import defaultdict
from pathlib import Path
from typing import Any

import numpy as np

from rag_engine import RAGEngine
from rag_engine.core.models import Candidate
from rag_engine.embeddings.providers import HashingEmbedder
from rag_engine.engine import IngestionSource
from rag_engine.evaluation.datasets import load_beir
from rag_engine.evaluation.runner import _IsolatedSettings, _rss_mb
from rag_engine.retrieval.retrievers import BM25Retriever, rank_candidates
from rag_engine.storage.sqlite import SQLiteStore
from rag_engine.storage.vectors import InMemoryVectorStore

COLLECTION = "bench"


def sql_bm25(store: SQLiteStore, sparse: BM25Retriever, query: str, limit: int) -> list[Candidate]:
    """The previous implementation: statistics and postings aggregated in SQL on every query."""
    terms = list(dict.fromkeys(sparse._tokenizer.tokenize(query)))
    total, avg_length = store.lexical_stats(COLLECTION)
    if not terms or total == 0:
        return []
    df = store.document_frequencies(COLLECTION, terms)
    idf = {t: float(np.log1p((total - n + 0.5) / (n + 0.5))) for t, n in df.items()}
    scores: dict[str, float] = defaultdict(float)
    avg_length = avg_length or 1.0
    # Same arithmetic and term order as the index, so equal scores are bitwise equal.
    rows = sorted(store.postings(COLLECTION, list(df)), key=lambda row: row[1])
    for chunk_id, term, tf, length in rows:
        norm = sparse.k1 * (1.0 - sparse.b + sparse.b * length / avg_length)
        scores[chunk_id] += idf[term] * (tf * (sparse.k1 + 1.0) / (tf + norm))
    return rank_candidates(list(scores.items()))[:limit]


def percentile(values: list[float], q: float) -> float:
    ordered = sorted(values)
    return ordered[min(len(ordered) - 1, round(q * (len(ordered) - 1)))]


def run(
    dataset_path: Path,
    replicas: int,
    limit: int,
    workdir: Path,
    *,
    writes: int = 200,
    check_after_writes: int = 50,
) -> dict[str, Any]:
    dataset = load_beir(dataset_path, "test")
    settings = _IsolatedSettings(
        data_dir=workdir,
        embedding={"provider": "hashing", "dimension": 64},
        vector_store={"provider": "memory"},
        chunking={"strategy": "recursive", "max_tokens": 256, "overlap_tokens": 32},
    )
    settings.data_dir.mkdir(parents=True, exist_ok=True)
    with RAGEngine(
        settings,
        store=SQLiteStore(settings.sqlite_path),
        vectors=InMemoryVectorStore(),
        embedder=HashingEmbedder(64),
    ) as engine:
        engine.create_collection(COLLECTION)
        start = time.perf_counter()
        sources = (
            IngestionSource(
                data=f"{doc.text or doc.title} replica{r}".encode(),
                filename=f"{doc.id}-{r}.txt",
                source_key=f"{doc.id}-{r}",
                title=doc.title or doc.id,
            )
            for r in range(replicas)
            for doc in dataset.corpus
        )
        engine.ingest_sources(COLLECTION, sources, total=replicas * len(dataset.corpus))
        ingest_seconds = time.perf_counter() - start
        store, sparse = engine.store, engine.sparse

        start = time.perf_counter()
        index = sparse.index(COLLECTION)
        build_ms = (time.perf_counter() - start) * 1000.0
        memory_after_build = _rss_mb()

        cached_ms: list[float] = []
        sql_ms: list[float] = []
        identical = 0
        max_score_diff = 0.0
        for query in dataset.queries:
            t0 = time.perf_counter()
            new = sparse.retrieve(query.text, COLLECTION, limit)
            t1 = time.perf_counter()
            old = sql_bm25(store, sparse, query.text, limit)
            t2 = time.perf_counter()
            cached_ms.append((t1 - t0) * 1000.0)
            sql_ms.append((t2 - t1) * 1000.0)
            if [c.chunk_id for c in new] == [c.chunk_id for c in old]:
                identical += 1
                diffs = [abs(a.score - b.score) for a, b in zip(new, old, strict=True)]
                max_score_diff = max([max_score_diff, *diffs])

        # Writes after the index exists are applied as deltas; the next query seals them.
        rebuilds = 0
        snapshot = store.lexical_snapshot

        def counting_snapshot(collection: str) -> Any:
            nonlocal rebuilds
            rebuilds += 1
            return snapshot(collection)

        store.lexical_snapshot = counting_snapshot  # type: ignore[method-assign]
        write_ms: list[float] = []
        after_write_ms: list[float] = []
        for i, doc in enumerate(dataset.corpus[:writes]):
            t0 = time.perf_counter()
            engine.ingest_sources(
                COLLECTION,
                [
                    IngestionSource(
                        data=f"{doc.text or doc.title} write{i}".encode(),
                        filename=f"{doc.id}-write{i}.txt",
                        source_key=f"{doc.id}-write{i}",
                        title=doc.title or doc.id,
                    )
                ],
            )
            t1 = time.perf_counter()
            sparse.retrieve(dataset.queries[i % len(dataset.queries)].text, COLLECTION, limit)
            t2 = time.perf_counter()
            write_ms.append((t1 - t0) * 1000.0)
            after_write_ms.append((t2 - t1) * 1000.0)
        identical_after_writes = sum(
            [c.chunk_id for c in sparse.retrieve(q.text, COLLECTION, limit)]
            == [c.chunk_id for c in sql_bm25(store, sparse, q.text, limit)]
            for q in dataset.queries[:check_after_writes]
        )

        return {
            "replicas": replicas,
            "documents": replicas * len(dataset.corpus),
            "chunks": index.size,
            "terms": len(index.vocab),
            "postings": index.postings_count,
            "queries": len(dataset.queries),
            "limit": limit,
            "ingest_seconds": round(ingest_seconds, 1),
            "index_build_ms": round(build_ms, 1),
            "index_array_mb": round(index.nbytes / 1024**2, 1),
            "memory_after_build": memory_after_build,
            "cached_p50_ms": round(statistics.median(cached_ms), 2),
            "cached_p95_ms": round(percentile(cached_ms, 0.95), 2),
            "sql_p50_ms": round(statistics.median(sql_ms), 2),
            "sql_p95_ms": round(percentile(sql_ms, 0.95), 2),
            "identical_rankings": identical,
            "max_score_abs_diff": max_score_diff,
            "writes": len(write_ms),
            "write_p50_ms": round(statistics.median(write_ms), 2) if write_ms else None,
            "query_after_write_p50_ms": (
                round(statistics.median(after_write_ms), 2) if after_write_ms else None
            ),
            "query_after_write_p95_ms": (
                round(percentile(after_write_ms, 0.95), 2) if after_write_ms else None
            ),
            "query_after_write_max_ms": round(max(after_write_ms), 2) if after_write_ms else None,
            "rebuilds_during_writes": rebuilds,
            "segments_after_writes": index.segment_count,
            "identical_after_writes": identical_after_writes,
            "checked_after_writes": min(check_after_writes, len(dataset.queries)),
        }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("dataset", type=Path)
    parser.add_argument("--replicas", type=int, nargs="+", default=[1])
    parser.add_argument("--limit", type=int, default=50, help="candidates per query (candidate_k)")
    parser.add_argument("--writes", type=int, default=200, help="one-document writes after build")
    parser.add_argument("--check", type=int, default=50, help="queries checked after writes")
    parser.add_argument("--json", type=Path, help="also write results to this file")
    args = parser.parse_args()

    results = []
    for replicas in args.replicas:
        with tempfile.TemporaryDirectory(prefix="bench-bm25-") as tmp:
            result = run(
                args.dataset,
                replicas,
                args.limit,
                Path(tmp),
                writes=args.writes,
                check_after_writes=args.check,
            )
        results.append(result)
        print(json.dumps(result), flush=True)

    print(
        "\n| chunks | postings | build | cached p50 / p95 | SQL p50 / p95 | identical |\n"
        "|---:|---:|---:|---:|---:|---:|"
    )
    for r in results:
        print(
            f"| {r['chunks']:,} | {r['postings']:,} | {r['index_build_ms']:,.0f} ms | "
            f"{r['cached_p50_ms']} / {r['cached_p95_ms']} ms | "
            f"{r['sql_p50_ms']} / {r['sql_p95_ms']} ms | {r['identical_rankings']}/{r['queries']} |"
        )
    if args.json:
        payload = {
            "machine": {"python": platform.python_version(), "platform": platform.platform()},
            "results": results,
        }
        args.json.write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")


if __name__ == "__main__":
    main()
