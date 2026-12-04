"""Reading benchmark report directories and comparing them query by query.

A report directory (written by :class:`rag_engine.evaluation.runner.BenchmarkRunner`) holds the
per-query metrics of every variant, so two variants, or the same variant in two reports, can be
compared with the paired tests in :mod:`rag_engine.evaluation.significance` over the judged
queries they share.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from rag_engine.core.errors import InvalidInputError
from rag_engine.evaluation.significance import PairedComparison, compare_paired


@dataclass(frozen=True)
class Report:
    path: Path
    manifest: dict[str, Any]
    results: dict[str, Any]
    per_query: dict[str, dict[str, dict[str, float]]]  # variant -> query id -> metrics

    @property
    def name(self) -> str:
        return str(self.manifest.get("benchmark", self.path.name))

    @property
    def variants(self) -> list[str]:
        return list(self.results)

    @property
    def fingerprint(self) -> str | None:
        value = self.manifest.get("dataset", {}).get("fingerprint_sha256")
        return str(value) if value is not None else None

    def scores(self, variant: str, metric: str) -> dict[str, float]:
        if variant not in self.per_query:
            raise InvalidInputError(f"report {self.path.name} has no variant '{variant}'")
        scores = {
            query_id: metrics[metric]
            for query_id, metrics in self.per_query[variant].items()
            if metric in metrics
        }
        if not scores:
            raise InvalidInputError(f"report {self.path.name} has no per-query metric '{metric}'")
        return scores


def load_report(path: str | Path) -> Report:
    root = Path(path)
    try:
        manifest = json.loads((root / "manifest.json").read_text(encoding="utf-8"))
        results = json.loads((root / "results.json").read_text(encoding="utf-8"))
        lines = (root / "per_query.jsonl").read_text(encoding="utf-8").splitlines()
    except (OSError, ValueError) as exc:
        raise InvalidInputError(f"{root} is not a readable benchmark report: {exc}") from exc
    per_query: dict[str, dict[str, dict[str, float]]] = {name: {} for name in results}
    for line in lines:
        if not line.strip():
            continue
        row = json.loads(line)
        scores = {**(row.get("metrics") or {}), **answer_scores(row.get("answer"))}
        if scores:
            per_query.setdefault(row["variant"], {})[str(row["query_id"])] = scores
    return Report(path=root, manifest=manifest, results=results, per_query=per_query)


ANSWER_SCORES = ("exact_match", "token_f1", "contains_answer")


def answer_scores(record: dict[str, Any] | None) -> dict[str, float]:
    """Per-question answer scores for paired comparisons: the accuracy metrics where scored, and
    ``correct_abstention`` (unanswerable) or ``false_abstention`` (answerable) as 0 or 1."""
    if not record:
        return {}
    scores = {name: float(record[name]) for name in ANSWER_SCORES if name in record}
    abstained = 1.0 if record.get("status") == "abstained" else 0.0
    if record.get("answerable", True):
        scores["false_abstention"] = abstained
    else:
        scores["correct_abstention"] = abstained
    return scores


def compare_scores(
    base: dict[str, float], new: dict[str, float], *, seed: int = 13
) -> PairedComparison | None:
    """Paired comparison over the query IDs both sides judged; ``None`` if there are none."""
    common = sorted(set(base) & set(new))
    if not common:
        return None
    return compare_paired([base[q] for q in common], [new[q] for q in common], seed=seed)


def compare_reports(
    base: Report,
    new: Report,
    *,
    metric: str = "ndcg@10",
    base_variant: str | None = None,
    new_variant: str | None = None,
    seed: int = 13,
) -> dict[str, Any]:
    """Compare variants of two reports (or two variants of one report) on ``metric``."""
    if (base_variant is None) != (new_variant is None):
        raise InvalidInputError("give both --base-variant and --new-variant, or neither")
    if base_variant is not None and new_variant is not None:
        pairs = [(base_variant, new_variant)]
    else:
        pairs = [(v, v) for v in base.variants if v in new.variants]
        if not pairs:
            raise InvalidInputError("the reports have no variant in common; name a pair")
    warnings = []
    if base.fingerprint != new.fingerprint:
        warnings.append("the reports used different dataset files (fingerprints differ)")
    rows = []
    for left, right in pairs:
        a, b = base.scores(left, metric), new.scores(right, metric)
        if set(a) != set(b):
            warnings.append(
                f"{left} vs {right}: compared on the {len(set(a) & set(b))} queries both judged "
                f"({len(a)} and {len(b)} judged)"
            )
        comparison = compare_scores(a, b, seed=seed)
        rows.append(
            {
                "base_variant": left,
                "new_variant": right,
                **(comparison.as_dict() if comparison else {"n": 0}),
                "identical": a == b,
            }
        )
    return {
        "metric": metric,
        "base": str(base.path),
        "new": str(new.path),
        "comparisons": rows,
        "warnings": warnings,
    }


def format_p(p: float) -> str:
    return "<0.001" if p < 0.001 else f"{p:.3f}"


def render_comparison(result: dict[str, Any]) -> str:
    metric = result["metric"]
    lines = [
        f"# Comparison on {metric}",
        "",
        f"- Base: `{Path(result['base']).name}`",
        f"- New: `{Path(result['new']).name}`",
        "",
        f"| Base variant | New variant | Queries | Base {metric} | New {metric} | Difference "
        "| 95% interval | p | Identical |",
        "|---|---|---:|---:|---:|---:|---|---:|---|",
    ]
    for row in result["comparisons"]:
        if not row["n"]:
            lines.append(
                f"| {row['base_variant']} | {row['new_variant']} | 0 | - | - | - | - | - | - |"
            )
            continue
        lines.append(
            f"| {row['base_variant']} | {row['new_variant']} | {row['n']} "
            f"| {row['mean_a']:.4f} | {row['mean_b']:.4f} | {row['difference']:+.4f} "
            f"| [{row['ci_low']:+.4f}, {row['ci_high']:+.4f}] | {format_p(row['p_value'])} "
            f"| {'yes' if row['identical'] else 'no'} |"
        )
    if result["warnings"]:
        lines += ["", *(f"- Warning: {w}" for w in result["warnings"])]
    lines += [
        "",
        "Difference = new - base, averaged over the queries both sides judged. The interval is a "
        "paired bootstrap (10,000 resamples); p is a two-sided paired randomization test "
        "(10,000 sign flips), not adjusted for multiple comparisons.",
        "",
    ]
    return "\n".join(lines)
