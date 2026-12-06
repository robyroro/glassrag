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
import subprocess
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

from rag_engine import __version__
from rag_engine.config import Settings
from rag_engine.core.errors import ConfigurationError, InvalidInputError
from rag_engine.core.models import MAX_QUERY_CHARS, IngestionStatus, RetrievedChunk
from rag_engine.engine import IngestionSource, RAGEngine
from rag_engine.evaluation.answers import answer_record, summarize_answers
from rag_engine.evaluation.catalog import catalog_check
from rag_engine.evaluation.datasets import EvalDataset, load_beir
from rag_engine.evaluation.evidence import (
    LocatedEvidence,
    SelectedChunk,
    evidence_metrics,
    locate_evidence,
    span_scores,
)
from rag_engine.evaluation.metrics import complete_at_k, latency_summary, retrieval_metrics
from rag_engine.factory import build_generator, build_reranker
from rag_engine.ingestion.detect import detect_format
from rag_engine.ingestion.parsers import parse

COLLECTION = "bench"
_INDEX_KEYS = ("embedding", "chunking")
# Metadata key that records each benchmark document's corpus ID, for the "document" scope.
DOC_KEY = "bench_doc"
SCOPES = frozenset({"corpus", "document"})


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
    unanswerable_queries: int | None = None
    base: dict[str, Any] = field(default_factory=dict)
    variants: tuple[Variant, ...] = ()
    generation_variants: tuple[str, ...] = ()
    pricing: dict[str, dict[str, float]] = field(default_factory=dict)
    ignore_identical_ids: bool = False
    scopes: tuple[str, ...] = ("corpus",)
    evidence_budgets: tuple[int, ...] = ()
    evidence_returned: bool = False
    context_budgets: tuple[int, ...] = ()
    source: Path | None = None

    @property
    def needs_evidence(self) -> bool:
        return bool(self.evidence_budgets or self.evidence_returned or self.context_budgets)

    def result_name(self, variant: str, scope: str) -> str:
        """Variant name in results: suffixed with ``@scope`` unless only the corpus scope runs."""
        return variant if self.scopes == ("corpus",) else f"{variant}@{scope}"


def deep_merge(base: dict[str, Any], override: dict[str, Any]) -> dict[str, Any]:
    merged = copy.deepcopy(base)
    for key, value in override.items():
        if isinstance(value, dict) and isinstance(merged.get(key), dict):
            merged[key] = deep_merge(merged[key], value)
        else:
            merged[key] = copy.deepcopy(value)
    return merged


def _read_config(path: Path, chain: tuple[Path, ...] = ()) -> dict[str, Any]:
    """Read a benchmark TOML file, resolving ``extends`` (parent first, child merged over it).

    Relative paths (``dataset``, ``extends``) are resolved against the file that names them, and
    lists such as ``variants`` replace the parent's instead of being merged.
    """
    path = path.resolve()
    if path in chain:
        cycle = " -> ".join(p.name for p in (*chain, path))
        raise ConfigurationError(f"benchmark config extends itself: {cycle}")
    try:
        raw = tomllib.loads(path.read_text(encoding="utf-8"))
    except (OSError, tomllib.TOMLDecodeError) as exc:
        raise ConfigurationError(f"cannot read benchmark config {path}: {exc}") from exc
    if "dataset" in raw:
        dataset = Path(str(raw["dataset"]))
        raw["dataset"] = str(
            dataset if dataset.is_absolute() else (path.parent / dataset).resolve()
        )
    parent = raw.pop("extends", None)
    if parent is None:
        return raw
    parent_path = Path(str(parent))
    if not parent_path.is_absolute():
        parent_path = path.parent / parent_path
    return deep_merge(_read_config(parent_path, (*chain, path)), raw)


def load_benchmark_config(path: str | Path) -> BenchmarkConfig:
    path = Path(path)
    raw = _read_config(path)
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
    scopes = tuple(str(s) for s in raw.get("scopes", ("corpus",)))
    if not scopes or set(scopes) - SCOPES or len(set(scopes)) != len(scopes):
        raise ConfigurationError(f"scopes must be distinct values of {sorted(SCOPES)}")
    budgets = tuple(sorted({int(b) for b in raw.get("evidence_budgets", ())}))
    if any(b <= 0 for b in budgets):
        raise ConfigurationError("evidence_budgets must be positive token counts")
    evidence_returned = bool(raw.get("evidence_returned", False))
    if evidence_returned and budgets:
        raise ConfigurationError(
            "evidence_returned measures the hits a variant returns (its top_k and adaptive depth);"
            " evidence_budgets fill a budget from the candidates: choose one"
        )
    context_budgets = tuple(sorted({int(b) for b in raw.get("context_budgets", ())}))
    if any(b <= 0 for b in context_budgets):
        raise ConfigurationError("context_budgets must be positive token counts")
    if context_budgets and budgets:
        raise ConfigurationError(
            "context_budgets assemble the context from the hits a variant returns;"
            " evidence_budgets fill a budget from the candidates: choose one"
        )
    return BenchmarkConfig(
        name=str(raw.get("name", path.stem)),
        dataset=dataset,
        split=str(raw.get("split", "test")),
        k_values=tuple(sorted({int(k) for k in raw.get("k_values", (1, 3, 5, 10))})),
        seed=int(raw.get("seed", 13)),
        max_queries=int(raw.get("max_queries", 0)),
        unanswerable_queries=(
            int(raw["unanswerable_queries"]) if "unanswerable_queries" in raw else None
        ),
        base=dict(raw.get("base", {})),
        variants=variants,
        generation_variants=tuple(generation.get("variants", ())),
        pricing=dict(generation.get("pricing", {})),
        ignore_identical_ids=bool(raw.get("ignore_identical_ids", False)),
        scopes=scopes,
        evidence_budgets=budgets,
        evidence_returned=evidence_returned,
        context_budgets=context_budgets,
        source=path.resolve(),
    )


def git_state(directory: Path | None = None) -> dict[str, Any]:
    """Commit and dirty flag of the working tree, or ``None`` values outside a git checkout."""
    cwd = directory or Path.cwd()
    try:
        commit = subprocess.run(
            ["git", "rev-parse", "HEAD"],  # noqa: S607 - git from PATH is intended
            cwd=cwd,
            capture_output=True,
            text=True,
            timeout=10,
            check=True,
        ).stdout.strip()
        status = subprocess.run(
            ["git", "status", "--porcelain", "--untracked-files=no"],  # noqa: S607
            cwd=cwd,
            capture_output=True,
            text=True,
            timeout=10,
            check=True,
        ).stdout
    except (OSError, subprocess.SubprocessError):
        return {"commit": None, "dirty": None}
    return {"commit": commit or None, "dirty": bool(status.strip())}


def _versions() -> dict[str, str | None]:
    packages = [
        "numpy",
        "pydantic",
        "fastembed",
        "onnxruntime",
        "qdrant-client",
        "pypdf",
    ]
    versions: dict[str, str | None] = {"rag-engine": __version__}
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
            self.config.max_queries, self.config.seed, self.config.unanswerable_queries
        )
        if not dataset.queries:
            raise InvalidInputError("the dataset has no evaluable queries")
        # The engine rejects longer queries; a few datasets (ArguAna) have some.
        dataset, truncated = dataset.truncate_queries(MAX_QUERY_CHARS)
        if truncated:
            self.log(f"truncated {truncated} queries to {MAX_QUERY_CHARS} characters")
        catalog = catalog_check(dataset.path, dataset.split, dataset.fingerprint)
        if catalog is not None and not catalog["matches"]:
            self.log(
                f"warning: dataset {dataset.name} differs from the catalog entry "
                f"'{catalog['name']}' (fingerprint {dataset.fingerprint[:12]}..., expected "
                f"{str(catalog['expected_fingerprint'])[:12]}...)"
            )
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
            evidence = self._locate_evidence(dataset, next(iter(resolved.values())))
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
                        for scope in self.config.scopes:
                            name = self.config.result_name(variant.name, scope)
                            self.log(f"variant {name}: running {len(dataset.queries)} queries")
                            summary, rows = self._evaluate(
                                engine, dataset, doc_map, variant, scope=scope, evidence=evidence
                            )
                            summary["indexing"] = indexing
                            summary["index_group"] = index_number
                            summary["scope"] = scope
                            results[name] = summary
                            per_query.extend(rows)
                            models[name] = self._model_info(variant_settings, engine)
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
            "git": git_state(self.config.source.parent if self.config.source else None),
            "dataset": {
                "name": dataset.name,
                "path": str(dataset.path),
                "split": dataset.split,
                "fingerprint_sha256": dataset.fingerprint,
                "documents": len(dataset.corpus),
                "queries_evaluated": len(dataset.queries),
                "max_queries": self.config.max_queries,
                "unanswerable_queries_evaluated": sum(
                    1 for q in dataset.queries if not q.answerable
                ),
                "seed": self.config.seed,
                "ignore_identical_ids": self.config.ignore_identical_ids,
                "truncated_queries": truncated,
                "max_query_chars": MAX_QUERY_CHARS,
                "catalog": catalog,
            },
            "k_values": list(self.config.k_values),
            "models": models,
            "variants": {name: s.model_dump(mode="json") for name, s in resolved.items()},
            "scopes": list(self.config.scopes),
            "evidence_budgets": list(self.config.evidence_budgets),
            "evidence": {
                "queries": len(evidence),
                "passages": sum(e.passages for e in evidence.values()),
                "unlocated_passages": sum(e.unlocated for e in evidence.values()),
            }
            if self.config.needs_evidence
            else None,
            "evidence_returned": self.config.evidence_returned,
            "context_budgets": list(self.config.context_budgets),
            "metric_definitions": {
                "recall@k": "relevant documents in top k / all relevant documents",
                "precision@k": "relevant documents in top k / k",
                "mrr@k": "1 / rank of the first relevant document within k, else 0",
                "ndcg@k": "DCG (gain 2^grade-1, log2(rank+1) discount) / ideal DCG",
                "hit_rate@k": "1 if any relevant document is in the top k, else 0",
                "complete@k": "1 if every relevant document is in the top k, else 0 (multi-hop: "
                "all supporting passages retrieved)",
                "ranking_unit": "documents; each chunk hit maps to its document, first hit wins",
                "truncated_queries": "queries longer than max_query_chars (the engine's limit) "
                "are cut at the last space before it, identically for every variant",
                "ignore_identical_ids": "when true, a document whose ID equals the query ID is "
                "removed from the ranking before scoring (as in the BEIR toolkit)",
                "scope": "corpus: retrieve from the whole collection; document: retrieve only "
                "from the query's judged documents (metadata filter)",
                "evidence_recall@B": "chunks in rank order fill B tokens (the last one cut "
                "proportionally); mean fraction of evidence characters covered, best annotator",
                "evidence_hit@B": "1 if some evidence passage is at least half covered within B",
                "returned_*": "with evidence_returned: the hits the variant returns (top_k, "
                "adaptive depth): their number, tokens, evidence recall and hit with no budget",
                "context_*@B": "the context the assembler builds from the returned hits within B "
                "tokens (filters, document cap, compression): evidence recall and hit over the "
                "text it contains, its tokens and its chunks",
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
                filename=f"{doc.id}.{doc.format}",
                source_key=doc.id,
                title=doc.title or doc.id,
                metadata={DOC_KEY: doc.id},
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

    def _locate_evidence(
        self, dataset: EvalDataset, settings: Settings
    ) -> dict[str, LocatedEvidence]:
        """Evidence spans per query, in the extracted text that chunk offsets refer to."""
        if not self.config.needs_evidence:
            return {}
        wanted = {doc for q in dataset.queries if q.evidence for doc in dataset.qrels.get(q.id, {})}
        texts: dict[str, str] = {}
        for doc in dataset.corpus:
            if doc.id in wanted:
                data = (doc.text or doc.title).encode("utf-8")
                filename = f"{doc.id}.{doc.format}"
                texts[doc.id] = parse(data, detect_format(data, filename), settings.ingestion).text
        located: dict[str, LocatedEvidence] = {}
        for query in dataset.queries:
            judged = {d: texts[d] for d in dataset.qrels.get(query.id, {}) if d in texts}
            if query.evidence and judged:
                found = locate_evidence(query.evidence, judged)
                if found.sets:
                    located[query.id] = found
        passages = sum(e.passages for e in located.values())
        unlocated = sum(e.unlocated for e in located.values())
        self.log(
            f"evidence: {len(located)} queries, {passages - unlocated} of {passages} passages "
            "located in the extracted text"
        )
        return located

    def _evaluate(
        self,
        engine: RAGEngine,
        dataset: EvalDataset,
        doc_map: dict[str, str],
        variant: Variant,
        *,
        scope: str = "corpus",
        evidence: dict[str, LocatedEvidence] | None = None,
    ) -> tuple[dict[str, Any], list[dict[str, Any]]]:
        evidence = evidence or {}
        budgets = self.config.evidence_budgets
        evidence_sums: dict[str, float] = defaultdict(float)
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
        answer_records: list[dict[str, Any]] = []
        warnings: set[str] = set()
        top_k: int | None = min(max_k * 3, engine.settings.retrieval.candidate_k)
        if budgets:
            top_k = engine.settings.retrieval.candidate_k
        if self.config.evidence_returned or self.config.context_budgets:
            top_k = None  # the variant's own top_k and adaptive depth decide

        for query in dataset.queries:
            qrels = dataset.qrels.get(query.id, {})
            filters: dict[str, Any] | None = None
            if scope == "document":
                # The judged documents, else the one the query names (unanswerable questions).
                restrict = sorted(qrels) or (
                    [str(query.metadata["document"])] if query.metadata.get("document") else []
                )
                if not restrict:
                    continue  # no document to restrict to
                filters = {DOC_KEY: restrict}
            if generate:
                answer = engine.query(
                    query.text,
                    COLLECTION,
                    top_k=engine.settings.retrieval.top_k,
                    filters=filters,
                )
                retrieval = answer.retrieval
            else:
                answer = None
                retrieval = engine.retrieve(query.text, COLLECTION, top_k=top_k, filters=filters)
            warnings.update(retrieval.trace.warnings)
            ranked: list[str] = []
            for hit in retrieval.hits:
                doc = doc_map.get(hit.chunk.metadata.document_id)
                if doc is None or doc in ranked:
                    continue
                if self.config.ignore_identical_ids and doc == query.id:
                    continue
                ranked.append(doc)
            row: dict[str, Any] = {
                "variant": self.config.result_name(variant.name, scope),
                "query_id": query.id,
                "ranked_documents": ranked[:max_k],
                "stage_latency_ms": {s.name: s.latency_ms for s in retrieval.trace.stages},
                "retrieval_latency_ms": retrieval.trace.total_latency_ms,
            }
            multi = retrieval.trace.stage("multi_step")
            if multi is not None:
                row["multi_step"] = {
                    "queries": [r["query"] for r in multi.detail["rounds"]],
                    "stop_reason": multi.detail["stop_reason"],
                    "generation_ms": [r["generation_ms"] for r in multi.detail["rounds"][1:]],
                }
            graph = retrieval.trace.stage("graph")
            if graph is not None:
                chunk_docs = {
                    hit.chunk.id: doc_map.get(hit.chunk.metadata.document_id)
                    for hit in retrieval.hits
                }
                row["graph"] = {
                    "neighbours": graph.detail["neighbours"],
                    "entities": graph.detail["entities"],
                    "placed_documents": [
                        chunk_docs.get(p["chunk_id"]) for p in graph.detail["placed"]
                    ],
                    "build_ms": graph.detail["build_ms"],
                }
            for stage in retrieval.trace.stages:
                latencies[stage.name].append(stage.latency_ms)
            latencies["retrieval_total"].append(retrieval.trace.total_latency_ms)
            if qrels:
                judged += 1
                scores = retrieval_metrics(ranked, qrels, ks) | {
                    f"complete@{k}": complete_at_k(ranked, qrels, k) for k in ks
                }
                for name, value in scores.items():
                    sums[name] += value
                located = evidence.get(query.id)
                if self.config.needs_evidence and located is not None:
                    chunks = [
                        SelectedChunk(
                            document=doc_map.get(hit.chunk.metadata.document_id, ""),
                            char_start=hit.chunk.metadata.location.char_start,
                            char_end=hit.chunk.metadata.location.char_end,
                            token_count=hit.chunk.metadata.token_count,
                        )
                        for hit in retrieval.hits
                    ]
                    if self.config.evidence_returned:
                        returned = evidence_metrics(chunks, located, [10**9])
                        passage_scores = {
                            "returned_chunks": float(len(chunks)),
                            "returned_tokens": float(sum(c.token_count for c in chunks)),
                            "returned_evidence_recall": returned["evidence_recall@1000000000"],
                            "returned_evidence_hit": returned["evidence_hit@1000000000"],
                        }
                    else:
                        passage_scores = evidence_metrics(chunks, located, budgets)
                    for budget in self.config.context_budgets:
                        passage_scores |= self._context_scores(
                            engine, retrieval.hits, query.text, budget, doc_map, located
                        )
                    for name, value in passage_scores.items():
                        evidence_sums[name] += value
                    scores = {**scores, **passage_scores}
                row["metrics"] = scores
            if answer is not None:
                record = answer_record(
                    answer, answerable=query.answerable, references=query.answers
                )
                answer_records.append(record)
                if record["generation_latency_ms"] is not None:
                    latencies["generation"].append(record["generation_latency_ms"])
                row["answer"] = record
            rows.append(row)

        evaluated = sum(1 for q in dataset.queries if q.id in evidence)
        # Six decimals, so that tables printing three are not rounded twice (0.41753 would be
        # stored as 0.4175 and printed as 0.417).
        retrieval_summary = (
            {name: round(value / judged, 6) for name, value in sorted(sums.items())}
            if judged
            else {}
        )
        if evaluated:
            retrieval_summary |= {
                name: round(value / evaluated, 6) for name, value in sorted(evidence_sums.items())
            }
        summary: dict[str, Any] = {
            "queries": len(rows),
            "judged_queries": judged,
            "evidence_queries": evaluated if self.config.needs_evidence else None,
            "retrieval": retrieval_summary,
            "latency": {
                name: latency_summary(values) for name, values in sorted(latencies.items())
            },
            "warnings": sorted(warnings),
        }
        if generate:
            summary["generation"] = self._summarize_answers(answer_records, engine)
        return summary, rows

    @staticmethod
    def _context_scores(
        engine: RAGEngine,
        hits: Sequence[RetrievedChunk],
        query: str,
        budget: int,
        doc_map: dict[str, str],
        located: LocatedEvidence,
    ) -> dict[str, float]:
        """Evidence in the context ``query`` would assemble from ``hits`` within ``budget``."""
        context = engine.assembler.assemble(hits, budget_tokens=budget, query=query)
        spans: dict[str, list[tuple[int, int]]] = {}
        for item in context.items:
            location = item.chunk.metadata.location
            document = doc_map.get(item.chunk.metadata.document_id, "")
            spans.setdefault(document, []).extend(
                (location.char_start + start, location.char_start + end)
                for start, end in item.spans
            )
        recall, hit = span_scores(spans, located)
        return {
            f"context_evidence_recall@{budget}": recall,
            f"context_evidence_hit@{budget}": hit,
            f"context_tokens@{budget}": float(context.token_count),
            f"context_chunks@{budget}": float(len(context.items)),
        }

    def _summarize_answers(
        self, records: list[dict[str, Any]], engine: RAGEngine
    ) -> dict[str, Any]:
        summary = summarize_answers(records)
        model = engine.generator.model if engine.generator else None
        price = self.config.pricing.get(model or "")
        if price:
            summary["estimated_cost_usd"] = round(
                summary["prompt_tokens"] / 1e6 * price.get("input_per_million", 0.0)
                + summary["completion_tokens"] / 1e6 * price.get("output_per_million", 0.0),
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
        f"{manifest['dataset']['queries_evaluated']} queries"
        + (
            f" ({manifest['dataset']['truncated_queries']} truncated to "
            f"{manifest['dataset']['max_query_chars']} characters)"
            if manifest["dataset"].get("truncated_queries")
            else ""
        ),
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
    budgets = manifest.get("evidence_budgets") or []
    if budgets and any(f"evidence_recall@{budgets[0]}" in r["retrieval"] for r in results.values()):
        evidence = manifest.get("evidence") or {}
        lines += [
            "",
            "## Evidence within a token budget",
            "",
            f"{evidence.get('queries', 0)} queries with evidence; "
            f"{evidence.get('passages', 0) - evidence.get('unlocated_passages', 0)} of "
            f"{evidence.get('passages', 0)} evidence passages located in the extracted text.",
            "",
            "| Variant | "
            + " | ".join(f"Recall@{b}" for b in budgets)
            + f" | Hit@{budgets[-1]} | Chunks |",
            "|---|" + "---:|" * (len(budgets) + 2),
        ]
        for name, result in results.items():
            r = result["retrieval"]
            cells = [f"{r[f'evidence_recall@{b}']:.3f}" for b in budgets]
            cells.append(f"{r[f'evidence_hit@{budgets[-1]}']:.3f}")
            cells.append(f"{result['indexing']['chunks']:,}")
            lines.append(f"| {name} | " + " | ".join(cells) + " |")
        lines += [
            "",
            "Recall@B: chunks in rank order fill B tokens (the last one cut proportionally); mean "
            "fraction of the evidence characters they contain, best annotator. Hit@B: some "
            "passage at least half covered.",
        ]
    if manifest.get("evidence_returned"):
        lines += [
            "",
            "## Evidence in the returned hits",
            "",
            "| Variant | Hits | Tokens | Evidence recall | Evidence hit |",
            "|---|---:|---:|---:|---:|",
        ]
        for name, result in results.items():
            r = result["retrieval"]
            if "returned_tokens" not in r:
                continue
            lines.append(
                f"| {name} | {r['returned_chunks']:.2f} | {r['returned_tokens']:.0f} "
                f"| {r['returned_evidence_recall']:.3f} | {r['returned_evidence_hit']:.3f} |"
            )
        lines += [
            "",
            "Means over the queries with evidence: hits and tokens returned, and the fraction of "
            "evidence characters inside them (best annotator), with no budget.",
        ]
    context_budgets = manifest.get("context_budgets") or []
    if context_budgets:
        b = context_budgets
        lines += [
            "",
            "## Evidence in the assembled context",
            "",
            "| Variant | "
            + " | ".join(f"Recall@{x}" for x in b)
            + " | "
            + " | ".join(f"Hit@{x}" for x in b)
            + " | "
            + " | ".join(f"Chunks@{x}" for x in b)
            + " |",
            "|---|" + "---:|" * (3 * len(b)),
        ]
        for name, result in results.items():
            r = result["retrieval"]
            if f"context_evidence_recall@{b[0]}" not in r:
                continue
            cells = [f"{r[f'context_evidence_recall@{x}']:.3f}" for x in b]
            cells += [f"{r[f'context_evidence_hit@{x}']:.3f}" for x in b]
            cells += [f"{r[f'context_chunks@{x}']:.1f}" for x in b]
            lines.append(f"| {name} | " + " | ".join(cells) + " |")
        lines += [
            "",
            "Recall@B: fraction of the evidence characters inside the context the assembler "
            "builds within B tokens (best annotator); Hit@B: some passage at least half covered; "
            "Chunks@B: context items (whole, truncated or compressed chunks).",
        ]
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
