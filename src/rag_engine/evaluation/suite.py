"""Benchmark suites: several benchmark configs run as one unit, with a combined summary.

A suite TOML names benchmark configs (each a normal ``benchmark run`` file), a baseline variant
and a primary metric::

    name = "retrieval-v1"
    baseline = "bm25"
    metric = "ndcg@10"
    benchmarks = ["../configurations/suite/scifact.toml", ...]

Before anything is indexed, every dataset is checked to exist and to match its catalog entry, so
a long run does not fail on its fifth dataset. Each benchmark writes its usual report into the
suite directory; the suite adds ``suite.json`` and ``summary.md`` with the primary metric per
dataset and variant, a macro average, and every variant compared with the baseline per dataset
(paired bootstrap interval, randomization p-value, Holm-adjusted over the whole suite).
"""

from __future__ import annotations

import json
import re
import tomllib
from collections.abc import Callable
from dataclasses import dataclass, replace
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from rag_engine.core.errors import ConfigurationError, InvalidInputError
from rag_engine.evaluation.catalog import catalog_entry_for
from rag_engine.evaluation.datasets import fingerprint
from rag_engine.evaluation.reports import Report, compare_scores, format_p, load_report
from rag_engine.evaluation.runner import (
    BenchmarkConfig,
    BenchmarkRunner,
    git_state,
    load_benchmark_config,
    portable_paths,
)
from rag_engine.evaluation.significance import holm

_METRIC_RE = re.compile(
    r"^(recall|precision|mrr|ndcg|hit_rate|evidence_recall|evidence_hit"
    r"|context_evidence_recall|context_evidence_hit)@(\d+)$"
)


@dataclass(frozen=True)
class SuiteConfig:
    name: str
    benchmarks: tuple[BenchmarkConfig, ...]
    baseline: str
    metric: str = "ndcg@10"
    description: str = ""
    source: Path | None = None


def load_suite(path: str | Path) -> SuiteConfig:
    path = Path(path)
    try:
        raw = tomllib.loads(path.read_text(encoding="utf-8"))
    except (OSError, tomllib.TOMLDecodeError) as exc:
        raise ConfigurationError(f"cannot read suite {path}: {exc}") from exc
    entries = raw.get("benchmarks")
    if not isinstance(entries, list) or not entries:
        raise ConfigurationError("suite defines no benchmarks = [...]")
    if "baseline" not in raw:
        raise ConfigurationError("suite is missing 'baseline' (a variant name)")
    metric = str(raw.get("metric", "ndcg@10"))
    match = _METRIC_RE.match(metric)
    if match is None:
        raise ConfigurationError(f"unsupported suite metric '{metric}'")
    k = int(match.group(2))
    benchmarks = []
    for entry in entries:
        config_path = Path(str(entry))
        if not config_path.is_absolute():
            config_path = path.parent / config_path
        benchmarks.append(load_benchmark_config(config_path))
    baseline = str(raw["baseline"])
    for config in benchmarks:
        family = match.group(1)
        computed = (
            config.context_budgets
            if family.startswith("context")
            else config.evidence_budgets
            if family.startswith("evidence")
            else config.k_values
        )
        if k not in computed:
            raise ConfigurationError(f"benchmark '{config.name}' does not compute {metric}")
        result_names = {
            config.result_name(v.name, scope) for v in config.variants for scope in config.scopes
        }
        if baseline not in result_names:
            raise ConfigurationError(
                f"benchmark '{config.name}' has no baseline variant '{baseline}'"
            )
    names = [c.name for c in benchmarks]
    if len(set(names)) != len(names):
        raise ConfigurationError("benchmark names in a suite must be unique")
    return SuiteConfig(
        name=str(raw.get("name", path.stem)),
        benchmarks=tuple(benchmarks),
        baseline=baseline,
        metric=metric,
        description=str(raw.get("description", "")),
        source=path.resolve(),
    )


def preflight(suite: SuiteConfig, *, allow_modified: bool = False) -> list[str]:
    """Problems that would make the run fail or diverge from the catalog (empty if none)."""
    problems = []
    for config in suite.benchmarks:
        spec = catalog_entry_for(config.dataset)
        fetch_hint = (
            f"; run: rag-engine benchmark datasets fetch {spec.name}" if spec is not None else ""
        )
        try:
            digest = fingerprint(config.dataset, config.split)
        except InvalidInputError as exc:
            problems.append(f"{config.name}: {exc}{fetch_hint}")
            continue
        if spec is not None and not allow_modified:
            if spec.split != config.split:
                problems.append(
                    f"{config.name}: split '{config.split}' but the catalog's {spec.name} is "
                    f"evaluated on '{spec.split}'"
                )
            elif digest != spec.fingerprint:
                problems.append(
                    f"{config.name}: {config.dataset} differs from the catalog entry "
                    f"{spec.name} (pass --allow-modified to run it anyway)"
                )
            if spec.ignore_identical_ids and not config.ignore_identical_ids:
                problems.append(
                    f"{config.name}: the catalog says {spec.name} needs ignore_identical_ids = true"
                )
    return problems


class SuiteRunner:
    def __init__(
        self,
        suite: SuiteConfig,
        *,
        output_root: Path,
        max_queries: int | None = None,
        allow_modified: bool = False,
        log: Callable[[str], None] = lambda _msg: None,
    ) -> None:
        self.suite = suite
        self.output_root = output_root
        self.max_queries = max_queries
        self.allow_modified = allow_modified
        self.log = log

    def run(self) -> Path:
        problems = preflight(self.suite, allow_modified=self.allow_modified)
        if problems:
            raise ConfigurationError(
                "the suite cannot run:\n" + "\n".join(f"- {p}" for p in problems)
            )
        started_at = datetime.now(UTC)
        suite_dir = self.output_root / f"{started_at:%Y%m%dT%H%M%SZ}_{self.suite.name}"
        suite_dir.mkdir(parents=True, exist_ok=False)
        reports: list[tuple[BenchmarkConfig, Path]] = []
        for number, listed in enumerate(self.suite.benchmarks, start=1):
            config = (
                listed
                if self.max_queries is None
                else replace(listed, max_queries=self.max_queries)
            )
            self.log(f"[{number}/{len(self.suite.benchmarks)}] benchmark {config.name}")
            reports.append(
                (config, BenchmarkRunner(config, output_root=suite_dir, log=self.log).run())
            )
        finished_at = datetime.now(UTC)
        summary = summarize_suite(self.suite, [load_report(path) for _, path in reports])
        manifest = {
            "suite": self.suite.name,
            "description": self.suite.description,
            "config_file": str(self.suite.source) if self.suite.source else None,
            "started_at": started_at.isoformat(),
            "finished_at": finished_at.isoformat(),
            "git": git_state(self.suite.source.parent if self.suite.source else None),
            "metric": self.suite.metric,
            "baseline": self.suite.baseline,
            "max_queries": self.max_queries,
            "allow_modified": self.allow_modified,
            "benchmarks": [
                {
                    "name": config.name,
                    "config_file": str(config.source) if config.source else None,
                    "report": path.name,
                }
                for config, path in reports
            ],
            **summary,
        }
        manifest = portable_paths(manifest)
        (suite_dir / "suite.json").write_text(
            json.dumps(manifest, indent=2) + "\n", encoding="utf-8", newline="\n"
        )
        (suite_dir / "summary.md").write_text(
            render_suite_summary(manifest), encoding="utf-8", newline="\n"
        )
        return suite_dir


def _models(report: Report) -> dict[str, str]:
    described = {}
    for variant, info in report.manifest.get("models", {}).items():
        parts = [info.get("embedding", {}).get("model") or "?"]
        if info.get("reranker"):
            parts.append(f"rerank {info['reranker'].get('model')}")
        described[variant] = ", ".join(parts)
    return described


def summarize_suite(suite: SuiteConfig, reports: list[Report]) -> dict[str, Any]:
    metric = suite.metric
    variants: list[str] = []
    for report in reports:
        variants += [v for v in report.variants if v not in variants]
    results: dict[str, dict[str, float]] = {}
    datasets: dict[str, dict[str, Any]] = {}
    comparisons: list[dict[str, Any]] = []
    for report, config in zip(reports, suite.benchmarks, strict=True):
        results[report.name] = {
            v: report.results[v]["retrieval"][metric]
            for v in report.variants
            if metric in report.results[v].get("retrieval", {})
        }
        dataset = report.manifest.get("dataset", {})
        datasets[report.name] = {
            "dataset": dataset.get("name"),
            "split": dataset.get("split"),
            "documents": dataset.get("documents"),
            "queries": dataset.get("queries_evaluated"),
            "fingerprint_sha256": dataset.get("fingerprint_sha256"),
            "catalog": dataset.get("catalog"),
            "models": _models(report),
            "report": report.path.name,
        }
        base_scores = report.scores(suite.baseline, metric)
        for variant in report.variants:
            if variant == suite.baseline:
                continue
            comparison = compare_scores(
                base_scores, report.scores(variant, metric), seed=config.seed
            )
            if comparison is not None:
                comparisons.append(
                    {"benchmark": report.name, "variant": variant, **comparison.as_dict()}
                )
    adjusted = holm([c["p_value"] for c in comparisons])
    for row, p in zip(comparisons, adjusted, strict=True):
        row["p_holm"] = round(p, 6)
    macro = {}
    for variant in variants:
        values = [r[variant] for r in results.values() if variant in r]
        macro[variant] = {"mean": round(sum(values) / len(values), 6), "datasets": len(values)}
    return {
        "variants": variants,
        "datasets": datasets,
        "results": results,
        "macro_average": macro,
        "comparisons": comparisons,
    }


def render_suite_summary(manifest: dict[str, Any]) -> str:
    metric = manifest["metric"]
    variants: list[str] = manifest["variants"]
    benchmarks = list(manifest["results"])
    label = metric.replace("ndcg", "nDCG").replace("recall", "Recall").replace("mrr", "MRR")
    lines = [
        f"# Benchmark suite: {manifest['suite']}",
        "",
        *([manifest["description"], ""] if manifest.get("description") else []),
        f"- Started: {manifest['started_at']}; finished: {manifest['finished_at']}",
        f"- Commit: {manifest['git'].get('commit') or 'unknown'}"
        + (" (with uncommitted changes)" if manifest["git"].get("dirty") else ""),
        f"- Primary metric: {label}; baseline variant: `{manifest['baseline']}`",
        *(
            [f"- Queries sampled per dataset: {manifest['max_queries']}"]
            if manifest.get("max_queries")
            else []
        ),
        "",
        f"## {label}",
        "",
        "| Benchmark | Docs | Queries | " + " | ".join(variants) + " |",
        "|---|---:|---:|" + "---:|" * len(variants),
    ]
    for name in benchmarks:
        info = manifest["datasets"][name]
        row = manifest["results"][name]
        best = max(row.values()) if row else None
        cells = []
        for variant in variants:
            if variant not in row:
                cells.append("-")
                continue
            text = f"{row[variant]:.3f}"
            cells.append(f"**{text}**" if row[variant] == best else text)
        lines.append(
            f"| {name} | {info['documents']:,} | {info['queries']:,} | " + " | ".join(cells) + " |"
        )
    macro = manifest["macro_average"]
    lines.append(
        "| *Macro average* | | | "
        + " | ".join(
            f"{macro[v]['mean']:.3f}"
            + (f" ({macro[v]['datasets']})" if macro[v]["datasets"] != len(benchmarks) else "")
            for v in variants
        )
        + " |"
    )
    lines += [
        "",
        "Bold: best variant per benchmark. A macro average over fewer benchmarks than the suite "
        "has shows their number in parentheses, and is not comparable with the others.",
        "",
        f"## Against the baseline (`{manifest['baseline']}`)",
        "",
        "| Benchmark | Variant | Queries | Difference | 95% interval | p | p (Holm) |",
        "|---|---|---:|---:|---|---:|---:|",
    ]
    for c in manifest["comparisons"]:
        marker = " *" if c["p_holm"] < 0.05 else ""
        lines.append(
            f"| {c['benchmark']} | {c['variant']} | {c['n']} | {c['difference']:+.3f}{marker} "
            f"| [{c['ci_low']:+.3f}, {c['ci_high']:+.3f}] | {format_p(c['p_value'])} "
            f"| {format_p(c['p_holm'])} |"
        )
    lines += [
        "",
        f"Difference = variant - baseline in per-query {label}. Interval: paired bootstrap "
        "(10,000 resamples). p: two-sided paired randomization test (10,000 sign flips); "
        "p (Holm): adjusted over all comparisons in this table; * marks p (Holm) < 0.05.",
        "",
        "## Datasets and models",
        "",
        "| Benchmark | Dataset | Split | Catalog | Models per variant | Report |",
        "|---|---|---|---|---|---|",
    ]
    for name in benchmarks:
        info = manifest["datasets"][name]
        catalog = info.get("catalog")
        status = (
            "not catalogued"
            if catalog is None
            else ("matches" if catalog["matches"] else "**differs**") + f" ({catalog['name']})"
        )
        models = "; ".join(f"{v}: {m}" for v, m in info["models"].items())
        lines.append(
            f"| {name} | {info['dataset']} | {info['split']} | {status} | {models} "
            f"| [{info['report']}]({info['report']}/summary.md) |"
        )
    lines += [
        "",
        "Each benchmark's own summary has the full metric table, latency and indexing figures. "
        "See `suite.json` and each `manifest.json` for exact settings, versions and fingerprints.",
        "",
    ]
    return "\n".join(lines)
