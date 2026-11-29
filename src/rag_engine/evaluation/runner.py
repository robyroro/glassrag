"""Benchmark runner.

A benchmark is a TOML file naming a dataset, shared ``base`` settings and a list of ``variants``
(settings overrides). Variants that share index-affecting settings (embedding, chunking, lexical
tokenization) share one index, so comparing retrieval modes does not re-embed the corpus.

Each run writes a self-describing report directory::

    manifest.json    environment, package versions, model IDs/revisions, dataset fingerprint, config
    results.json     aggregate metrics and latency percentiles per variant
    per_query.jsonl  raw per-query rankings, metrics and stage latencies
    summary.md       a table generated from results.json

Environment variables do not influence benchmark settings, so a config file fully determines a run.
"""

from __future__ import annotations

import copy
import json
import os
import platform
import sys
import tempfile
import time
import tomllib
from collections import defaultdict
from collections.abc import Callable, Iterator, Sequence
from contextlib import contextmanager
from dataclasses import dataclass, field
from datetime import UTC, datetime
from importlib import metadata as importlib_metadata
from pathlib import Path
from typing import Any

from pydantic_settings import BaseSettings, PydanticBaseSettingsSource

from rag_engine.config import Settings
from rag_engine.core.errors import ConfigurationError, InvalidInputError
from rag_engine.core.models import AnswerStatus, IngestionStatus
from rag_engine.engine import IngestionSource, RAGEngine
from rag_engine.evaluation.datasets import EvalDataset, load_beir
from rag_engine.evaluation.metrics import (
    answer_contains,
    exact_match,
    percentile,
    retrieval_metrics,
    token_f1,
)
from rag_engine.factory import build_generator, build_reranker

COLLECTION = "bench"
_INDEX_KEYS = ("embedding", "chunking")


class _IsolatedSettings(Settings):
    """Settings built only from explicit values (no environment, no config file discovery)."""

    @classmethod
    def settings_customise_sources(
        cls,
        settings_cls: type[BaseSettings],
        init_settings: PydanticBaseSettingsSource,
        env_settings: PydanticBaseSettingsSource,
        dotenv_settings: PydanticBaseSettingsSource,
        file_secret_settings: PydanticBaseSettingsSource,
    ) -> tuple[PydanticBaseSettingsSource, ...]:
        return (init_settings,)


@dataclass(frozen=True)
class Variant:
    name: str
    overrides: dict[str, Any]


@dataclass(frozen=True)
class BenchmarkConfig:
    name: str
    dataset: Path
    split: str = "test"
    k_values: tuple[int, ...] = (1, 3, 5, 10)
    seed: int = 13
    max_queries: int = 0
    base: dict[str, Any] = field(default_factory=dict)
    variants: tuple[Variant, ...] = ()
    generation_variants: tuple[str, ...] = ()
    pricing: dict[str, dict[str, float]] = field(default_factory=dict)
    source: Path | None = None


def deep_merge(base: dict[str, Any], override: dict[str, Any]) -> dict[str, Any]:
    merged = copy.deepcopy(base)
    for key, value in override.items():
        if isinstance(value, dict) and isinstance(merged.get(key), dict):
            merged[key] = deep_merge(merged[key], value)
        else:
            merged[key] = copy.deepcopy(value)
    return merged


def load_benchmark_config(path: str | Path) -> BenchmarkConfig:
    path = Path(path)
    try:
        raw = tomllib.loads(path.read_text(encoding="utf-8"))
    except (OSError, tomllib.TOMLDecodeError) as exc:
        raise ConfigurationError(f"cannot read benchmark config {path}: {exc}") from exc
    try:
        dataset = Path(raw["dataset"])
        variants = tuple(
            Variant(name=str(v.pop("name")), overrides=v) for v in raw.get("variants", [])
        )
    except KeyError as exc:
        raise ConfigurationError(f"benchmark config is missing {exc}") from exc
    if not variants:
        raise ConfigurationError("benchmark config defines no [[variants]]")
    if len({v.name for v in variants}) != len(variants):
        raise ConfigurationError("variant names must be unique")
    generation = raw.get("generation", {})
    return BenchmarkConfig(
        name=str(raw.get("name", path.stem)),
        dataset=dataset if dataset.is_absolute() else (path.parent / dataset).resolve(),
        split=str(raw.get("split", "test")),
        k_values=tuple(sorted({int(k) for k in raw.get("k_values", (1, 3, 5, 10))})),
        seed=int(raw.get("seed", 13)),
        max_queries=int(raw.get("max_queries", 0)),
        base=dict(raw.get("base", {})),
        variants=variants,
        generation_variants=tuple(generation.get("variants", ())),
        pricing=dict(generation.get("pricing", {})),
        source=path.resolve(),
    )


def _versions() -> dict[str, str | None]:
    packages = [
        "rag-engine",
        "numpy",
        "pydantic",
        "fastembed",
        "onnxruntime",
        "qdrant-client",
        "pypdf",
    ]
    versions: dict[str, str | None] = {}
    for name in packages:
        try:
            versions[name] = importlib_metadata.version(name)
        except importlib_metadata.PackageNotFoundError:
            versions[name] = None
    return versions


def _hardware() -> dict[str, Any]:
    info: dict[str, Any] = {
        "platform": platform.platform(),
        "machine": platform.machine(),
        "processor": platform.processor() or None,
        "logical_cpus": os.cpu_count(),
        "python": sys.version.split()[0],
    }
    try:
        import psutil

        info["memory_total_gb"] = round(psutil.virtual_memory().total / 1024**3, 1)
    except ImportError:
        info["memory_total_gb"] = None
    return info


def _model_revision(cache_dir: Path, model: str) -> str | None:
    """Best-effort Hugging Face snapshot revision of a cached model; ``None`` when unknown."""
    folder = cache_dir / f"models--{model.replace('/', '--')}" / "snapshots"
    if not folder.is_dir():
        name = model.rsplit("/", maxsplit=1)[-1]
        candidates = list(cache_dir.glob(f"models--*--{name}*/snapshots"))
        if not candidates:
            return None
        folder = candidates[0]
    snapshots = sorted(p.name for p in folder.iterdir() if p.is_dir())
    return snapshots[-1] if len(snapshots) == 1 else (",".join(snapshots) or None)


def portable_paths(value: Any) -> Any:
    """Rewrite absolute local paths so reports can be shared without exposing user directories.

    Paths under the working directory become relative, temporary directories become ``<tmp>``,
    and paths under the home directory become ``~``.
    """
    prefixes = [
        (str(Path.cwd().resolve()), "."),
        (str(Path(tempfile.gettempdir()).resolve()), "<tmp>"),
        (str(Path.home().resolve()), "~"),
    ]

    def rewrite(text: str) -> str:
        for prefix, replacement in prefixes:
            for variant in (prefix, prefix.replace("\\", "/")):
                if text.lower().startswith(variant.lower()):
                    rest = text[len(variant) :].replace("\\", "/")
                    return replacement + rest
        return text

    if isinstance(value, dict):
        return {k: portable_paths(v) for k, v in value.items()}
    if isinstance(value, list):
        return [portable_paths(v) for v in value]
    if isinstance(value, str):
        return rewrite(value)
    return value


def _rss_mb() -> dict[str, float | None]:
    try:
        import psutil
    except ImportError:
        return {"rss_mb": None, "peak_mb": None}
    mem = psutil.Process().memory_info()
    peak = getattr(mem, "peak_wset", None)
    return {
        "rss_mb": round(mem.rss / 1024**2, 1),
        "peak_mb": round(peak / 1024**2, 1) if peak else None,
    }


def _latency_summary(values: Sequence[float]) -> dict[str, float]:
    if not values:
        return {}
    return {
        "mean_ms": round(sum(values) / len(values), 3),
        "p50_ms": round(percentile(values, 50), 3),
        "p95_ms": round(percentile(values, 95), 3),
        "max_ms": round(max(values), 3),
    }


class BenchmarkRunner:
    def __init__(
        self,
        config: BenchmarkConfig,
        *,
        output_root: Path,
        log: Callable[[str], None] = lambda _msg: None,
    ) -> None:
        self.config = config
        self.output_root = output_root
        self.log = log

    def _settings(self, variant: Variant, data_dir: Path) -> Settings:
        defaults: dict[str, Any] = {
            "vector_store": {"provider": "memory"},
            "embedding": {"cache_dir": str(Path(".rag-engine/models").resolve())},
            "reranking": {"cache_dir": str(Path(".rag-engine/models").resolve())},
        }
        merged = deep_merge(deep_merge(defaults, self.config.base), variant.overrides)
        merged["data_dir"] = str(data_dir)
        try:
            return _IsolatedSettings(**merged)
        except ValueError as exc:
            raise ConfigurationError(f"variant '{variant.name}': invalid settings: {exc}") from exc

    @contextmanager
    def _engine(self, settings: Settings) -> Iterator[RAGEngine]:
        engine = RAGEngine.from_settings(settings)
        try:
            yield engine
        finally:
            engine.close()

    def run(self) -> Path:
        started_at = datetime.now(UTC)
        dataset = load_beir(self.config.dataset, self.config.split).sample(
            self.config.max_queries, self.config.seed
        )
        if not dataset.queries:
            raise InvalidInputError("the dataset has no evaluable queries")
        self.log(
            f"dataset {dataset.name}: {len(dataset.corpus)} documents, "
            f"{len(dataset.queries)} queries"
        )

        groups: dict[str, list[Variant]] = defaultdict(list)
        resolved: dict[str, Settings] = {}
        with tempfile.TemporaryDirectory(prefix="rag-engine-bench-") as tmp:
            for variant in self.config.variants:
                settings = self._settings(variant, Path(tmp) / "probe")
                resolved[variant.name] = settings
                key = json.dumps(
                    {k: settings.model_dump(mode="json")[k] for k in _INDEX_KEYS}
                    | {"sparse": settings.retrieval.sparse.model_dump(mode="json")},
                    sort_keys=True,
                )
                groups[key].append(variant)

            results: dict[str, Any] = {}
            per_query: list[dict[str, Any]] = []
            models: dict[str, Any] = {}
            for index_number, variants in enumerate(groups.values()):
                data_dir = Path(tmp) / f"index-{index_number}"
                settings = self._settings(variants[0], data_dir)
                with self._engine(settings) as engine:
                    indexing = self._index(engine, dataset)
                    doc_map = {
                        doc.id: doc.source_key
                        for doc in engine.store.list_documents(COLLECTION, 10**9)
                    }
                    for variant in variants:
                        variant_settings = self._settings(variant, data_dir)
                        engine.reconfigure(
                            variant_settings,
                            reranker=build_reranker(variant_settings),
                            generator=build_generator(variant_settings.generation),
                        )
                        self.log(f"variant {variant.name}: running {len(dataset.queries)} queries")
                        summary, rows = self._evaluate(engine, dataset, doc_map, variant)
                        summary["indexing"] = indexing
                        summary["index_group"] = index_number
                        results[variant.name] = summary
                        per_query.extend(rows)
                        models[variant.name] = self._model_info(variant_settings, engine)
            finished_at = datetime.now(UTC)

        report_dir = (
            self.output_root / f"{started_at.strftime('%Y%m%dT%H%M%SZ')}_{self.config.name}"
        )
        report_dir.mkdir(parents=True, exist_ok=False)
        manifest = {
            "benchmark": self.config.name,
            "config_file": str(self.config.source) if self.config.source else None,
            "started_at": started_at.isoformat(),
            "finished_at": finished_at.isoformat(),
            "hardware": _hardware(),
            "software": _versions(),
            "dataset": {
                "name": dataset.name,
                "path": str(dataset.path),
                "split": dataset.split,
                "fingerprint_sha256": dataset.fingerprint,
                "documents": len(dataset.corpus),
                "queries_evaluated": len(dataset.queries),
                "max_queries": self.config.max_queries,
                "seed": self.config.seed,
            },
            "k_values": list(self.config.k_values),
            "models": models,
            "variants": {name: s.model_dump(mode="json") for name, s in resolved.items()},
            "metric_definitions": {
                "recall@k": "relevant documents in top k / all relevant documents",
                "precision@k": "relevant documents in top k / k",
                "mrr@k": "1 / rank of the first relevant document within k, else 0",
                "ndcg@k": "DCG (gain 2^grade-1, log2(rank+1) discount) / ideal DCG",
                "hit_rate@k": "1 if any relevant document is in the top k, else 0",
                "ranking_unit": "documents; each chunk hit maps to its document, first hit wins",
                "answer_metrics": "EM, token F1, containment (SQuAD normalization)",
                "abstentions": "an abstention on an answerable query scores 0 on answer metrics",
                "judging": "all metrics are deterministic; no model-judged metrics are computed",
            },
        }
        manifest = portable_paths(manifest)
        (report_dir / "manifest.json").write_text(json.dumps(manifest, indent=2), encoding="utf-8")
        (report_dir / "results.json").write_text(json.dumps(results, indent=2), encoding="utf-8")
        with (report_dir / "per_query.jsonl").open("w", encoding="utf-8") as handle:
            for row in per_query:
                handle.write(json.dumps(row, ensure_ascii=False) + "\n")
        (report_dir / "summary.md").write_text(render_summary(manifest, results), encoding="utf-8")
        return report_dir

    def _index(self, engine: RAGEngine, dataset: EvalDataset) -> dict[str, Any]:
        engine.create_collection(COLLECTION)
        before = _rss_mb()
        start = time.perf_counter()
        sources = (
            IngestionSource(
                data=(doc.text or doc.title).encode("utf-8"),
                filename=f"{doc.id}.txt",
                source_key=doc.id,
                title=doc.title or doc.id,
            )
            for doc in dataset.corpus
        )
        report = engine.ingest_sources(COLLECTION, sources, total=len(dataset.corpus))
        elapsed = time.perf_counter() - start
        chunks = sum(item.chunk_count for item in report.items)
        failed = report.count(IngestionStatus.FAILED)
        after = _rss_mb()
        self.log(
            f"indexed {len(report.items) - failed} documents ({chunks} chunks) in {elapsed:.1f}s"
        )
        return {
            "documents": len(report.items),
            "failed_documents": failed,
            "duplicate_documents": report.count(IngestionStatus.DUPLICATE),
            "chunks": chunks,
            "seconds": round(elapsed, 3),
            "documents_per_second": round(len(report.items) / elapsed, 2) if elapsed else None,
            "chunks_per_second": round(chunks / elapsed, 2) if elapsed else None,
            "memory_before": before,
            "memory_after": after,
        }

    def _evaluate(
        self, engine: RAGEngine, dataset: EvalDataset, doc_map: dict[str, str], variant: Variant
    ) -> tuple[dict[str, Any], list[dict[str, Any]]]:
        ks = self.config.k_values
        max_k = max(ks)
        sums: dict[str, float] = defaultdict(float)
        latencies: dict[str, list[float]] = defaultdict(list)
        rows: list[dict[str, Any]] = []
        judged = 0
        generate = variant.name in self.config.generation_variants
        if generate and engine.generator is None:
            raise ConfigurationError(
                f"variant '{variant.name}' requests generation but none is configured"
            )
        answer_stats: dict[str, float] = defaultdict(float)
        warnings: set[str] = set()
        top_k = min(max_k * 3, engine.settings.retrieval.candidate_k)

        for query in dataset.queries:
            qrels = dataset.qrels.get(query.id, {})
            if generate:
                answer = engine.query(query.text, COLLECTION, top_k=engine.settings.retrieval.top_k)
                retrieval = answer.retrieval
            else:
                answer = None
                retrieval = engine.retrieve(query.text, COLLECTION, top_k=top_k)
            warnings.update(retrieval.trace.warnings)
            ranked: list[str] = []
            for hit in retrieval.hits:
                doc = doc_map.get(hit.chunk.metadata.document_id)
                if doc is not None and doc not in ranked:
                    ranked.append(doc)
            row: dict[str, Any] = {
                "variant": variant.name,
                "query_id": query.id,
                "ranked_documents": ranked[:max_k],
                "stage_latency_ms": {s.name: s.latency_ms for s in retrieval.trace.stages},
                "retrieval_latency_ms": retrieval.trace.total_latency_ms,
            }
            for stage in retrieval.trace.stages:
                latencies[stage.name].append(stage.latency_ms)
            latencies["retrieval_total"].append(retrieval.trace.total_latency_ms)
            if qrels:
                judged += 1
                scores = retrieval_metrics(ranked, qrels, ks)
                row["metrics"] = scores
                for name, value in scores.items():
                    sums[name] += value
            if answer is not None:
                row["answer"] = self._score_answer(answer, query, answer_stats, latencies)
            rows.append(row)

        summary: dict[str, Any] = {
            "queries": len(dataset.queries),
            "judged_queries": judged,
            "retrieval": {name: round(value / judged, 4) for name, value in sorted(sums.items())}
            if judged
            else {},
            "latency": {
                name: _latency_summary(values) for name, values in sorted(latencies.items())
            },
            "warnings": sorted(warnings),
        }
        if generate:
            summary["generation"] = self._summarize_answers(answer_stats, engine)
        return summary, rows

    def _score_answer(
        self,
        answer: Any,
        query: Any,
        stats: dict[str, float],
        latencies: dict[str, list[float]],
    ) -> dict[str, Any]:
        abstained = answer.status is AnswerStatus.ABSTAINED
        record: dict[str, Any] = {
            "status": answer.status.value,
            "text": answer.text,
            "valid_citations": len(answer.citations),
            "invalid_citations": len(answer.invalid_citation_markers),
            "context_tokens": answer.context.token_count,
        }
        supports = [c.lexical_support for c in answer.citations if c.lexical_support is not None]
        record["citation_lexical_support"] = supports
        stats["support_sum"] += sum(supports)
        stats["support_n"] += len(supports)
        stats["low_support"] += sum(1 for s in supports if s < 0.5)
        stats["context_tokens"] += answer.context.token_count
        stats["valid_citations"] += len(answer.citations)
        stats["invalid_citations"] += len(answer.invalid_citation_markers)
        stats["answers"] += 1
        if answer.generation is not None:
            latencies["generation"].append(answer.generation.latency_ms)
            usage = answer.generation.usage
            stats["prompt_tokens"] += usage.prompt_tokens or 0
            stats["completion_tokens"] += usage.completion_tokens or 0
        if query.answerable:
            stats["answerable"] += 1
            stats["false_abstentions"] += abstained
            if query.answers:
                # An abstention on an answerable question scores 0, so declining to answer is
                # never rewarded by the accuracy metrics.
                text = "" if abstained else answer.text
                record["exact_match"] = exact_match(text, query.answers)
                record["token_f1"] = token_f1(text, query.answers)
                record["contains_answer"] = answer_contains(text, query.answers)
                stats["scored"] += 1
                stats["exact_match"] += record["exact_match"]
                stats["token_f1"] += record["token_f1"]
                stats["contains_answer"] += record["contains_answer"]
                if not abstained:
                    stats["answered_scored"] += 1
                    stats["answered_contains_answer"] += record["contains_answer"]
            stats["unsupported"] += answer.status is AnswerStatus.UNSUPPORTED
        else:
            stats["unanswerable"] += 1
            stats["correct_abstentions"] += abstained
        return record

    def _summarize_answers(self, stats: dict[str, float], engine: RAGEngine) -> dict[str, Any]:
        def ratio(a: str, b: str) -> float | None:
            return round(stats[a] / stats[b], 4) if stats[b] else None

        cited = stats["valid_citations"] + stats["invalid_citations"]
        summary: dict[str, Any] = {
            "answers": int(stats["answers"]),
            "answerable": int(stats["answerable"]),
            "unanswerable": int(stats["unanswerable"]),
            "scored_answers": int(stats["scored"]),
            "exact_match": ratio("exact_match", "scored"),
            "token_f1": ratio("token_f1", "scored"),
            "contains_answer": ratio("contains_answer", "scored"),
            "contains_answer_when_answered": ratio("answered_contains_answer", "answered_scored"),
            "citation_validity": round(stats["valid_citations"] / cited, 4) if cited else None,
            "mean_citation_lexical_support": ratio("support_sum", "support_n"),
            "low_support_citation_rate": ratio("low_support", "support_n"),
            "unsupported_rate": ratio("unsupported", "answerable"),
            "false_abstention_rate": ratio("false_abstentions", "answerable"),
            "correct_abstention_rate": ratio("correct_abstentions", "unanswerable"),
            "mean_context_tokens": ratio("context_tokens", "answers"),
            "prompt_tokens": int(stats["prompt_tokens"]),
            "completion_tokens": int(stats["completion_tokens"]),
        }
        model = engine.generator.model if engine.generator else None
        price = self.config.pricing.get(model or "")
        if price:
            summary["estimated_cost_usd"] = round(
                stats["prompt_tokens"] / 1e6 * price.get("input_per_million", 0.0)
                + stats["completion_tokens"] / 1e6 * price.get("output_per_million", 0.0),
                6,
            )
            summary["pricing_used"] = price
        return summary

    @staticmethod
    def _model_info(settings: Settings, engine: RAGEngine) -> dict[str, Any]:
        cache = settings.model_cache_dir
        info: dict[str, Any] = {
            "embedding": {
                "provider": engine.embedder.provider,
                "model": engine.embedder.model,
                "dimension": engine.embedder.dimension,
                "revision": _model_revision(cache, settings.embedding.model)
                if settings.embedding.provider == "fastembed"
                else None,
            },
            "reranker": None,
            "generation": None,
        }
        if engine.reranker is not None:
            rcache = settings.reranking.cache_dir or cache
            info["reranker"] = {
                "model": engine.reranker.model,
                "revision": _model_revision(rcache, engine.reranker.model),
            }
        if engine.generator is not None:
            info["generation"] = {
                "provider": engine.generator.provider,
                "model": engine.generator.model,
            }
        return info


def render_summary(manifest: dict[str, Any], results: dict[str, Any]) -> str:
    ks = manifest["k_values"]
    k = max(ks)
    mid = 5 if 5 in ks else ks[len(ks) // 2]
    metric_keys = [f"ndcg@{k}", *([f"recall@{mid}"] if mid != k else []), f"recall@{k}", f"mrr@{k}"]
    metric_keys.append("hit_rate@1" if 1 in ks else f"hit_rate@{min(ks)}")
    labels = {"ndcg": "nDCG", "recall": "Recall", "mrr": "MRR", "hit_rate": "Hit"}
    columns = [f"{labels[key.split('@')[0]]}@{key.split('@')[1]}" for key in metric_keys] + [
        "p50 ms",
        "p95 ms",
    ]
    lines = [
        f"# Benchmark: {manifest['benchmark']}",
        "",
        f"- Dataset: `{manifest['dataset']['name']}` ({manifest['dataset']['split']}), "
        f"{manifest['dataset']['documents']} documents, "
        f"{manifest['dataset']['queries_evaluated']} queries",
        f"- Started: {manifest['started_at']}",
        f"- Hardware: {manifest['hardware']['platform']}, "
        f"{manifest['hardware']['logical_cpus']} logical CPUs",
        "- Ranking unit: documents (chunk hits mapped to their source document)",
        "",
        "| Variant | " + " | ".join(columns) + " |",
        "|---|" + "---:|" * len(columns),
    ]
    for name, result in results.items():
        r = result["retrieval"]
        lat = result["latency"].get("retrieval_total", {})

        def fmt(key: str, r: dict[str, float] = r) -> str:
            return f"{r[key]:.3f}" if key in r else "-"

        values = [
            *(fmt(key) for key in metric_keys),
            f"{lat.get('p50_ms', float('nan')):.1f}",
            f"{lat.get('p95_ms', float('nan')):.1f}",
        ]
        lines.append(f"| {name} | " + " | ".join(values) + " |")
    generation = {n: r["generation"] for n, r in results.items() if "generation" in r}
    if generation:
        lines += [
            "",
            "## Answers",
            "",
            "| Variant | Contains answer | Token F1 | Citation validity | Unsupported "
            "| Correct abstention | False abstention | Mean context tokens | Generation p50 ms |",
            "|---|---:|---:|---:|---:|---:|---:|---:|---:|",
        ]
        for name, g in generation.items():
            rates = [
                g.get("contains_answer"),
                g.get("token_f1"),
                g.get("citation_validity"),
                g.get("unsupported_rate"),
                g.get("correct_abstention_rate"),
                g.get("false_abstention_rate"),
            ]
            context = g.get("mean_context_tokens")
            gen_p50 = results[name]["latency"].get("generation", {}).get("p50_ms")
            cells = ["-" if c is None else f"{c:.3f}" for c in rates]
            cells += ["-" if v is None else f"{v:.1f}" for v in (context, gen_p50)]
            lines.append(f"| {name} | " + " | ".join(cells) + " |")
    lines += [
        "",
        "Retrieval latency is wall-clock time per query over all retrieval stages, in-process.",
        "Answer metrics are deterministic string comparisons; no model judges the answers.",
        "See `manifest.json` for exact configuration, versions and model revisions.",
        "",
    ]
    return "\n".join(lines)
