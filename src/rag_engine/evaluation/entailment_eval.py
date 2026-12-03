"""How well do citation checks separate supported from unsupported citations? (SciFact claims)

SciFact (Wadden et al., EMNLP 2020) pairs scientific claims with abstracts that an expert judged
to SUPPORT or CONTRADICT them, citing the rationale sentences, and lists abstracts cited for
claims that turned out to have no evidence (NEI, "not enough info"). Each (claim, abstract) pair
is a citation as the engine would check it: the claim plays the answer sentence, the abstract the
cited passage.

* ``supported``: SUPPORT pairs are positives, CONTRADICT and NEI pairs negatives; a citation check
  should score positives higher (AUROC) and, at its threshold, accept positives and flag the rest.
* ``contradiction``: CONTRADICT versus SUPPORT pairs, scored by the contradiction probability.

The train split chooses the threshold of each checker (best balanced accuracy); the dev split
reports. All scores are deterministic for a given model file.
"""

from __future__ import annotations

import json
import tarfile
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import numpy as np

from rag_engine.core.errors import InvalidInputError
from rag_engine.evaluation.catalog import SourceFile
from rag_engine.evaluation.reports import format_p
from rag_engine.grounding.citations import lexical_support
from rag_engine.grounding.entailment import EntailmentScorer

SCIFACT_CLAIMS = SourceFile(
    url="https://scifact.s3-us-west-2.amazonaws.com/release/latest/data.tar.gz",
    sha256="11c621288d41ac144d29b13b0f8503b3820b7d6e8b1f6ff24dff335c196d76be",
    size=3115079,
    role="scifact_claims",
)
_MEMBERS = {
    "train": "data/claims_train.jsonl",
    "dev": "data/claims_dev.jsonl",
    "corpus": "data/corpus.jsonl",
}
_MAX_MEMBER_BYTES = 64 * 1024**2
LABELS = ("SUPPORT", "CONTRADICT", "NEI")


@dataclass(frozen=True)
class ClaimPair:
    claim_id: int
    split: str
    label: str
    claim: str
    doc_id: str
    title: str
    sentences: tuple[str, ...]
    rationale: tuple[int, ...]

    def premise(self, kind: str) -> str:
        if kind == "rationale" and self.rationale:
            body = " ".join(self.sentences[i] for i in self.rationale)
        else:
            body = " ".join(self.sentences)
        return f"{self.title}\n{body}"


def _read_member(tar: tarfile.TarFile, name: str) -> list[dict[str, Any]]:
    try:
        info = tar.getmember(name)
    except KeyError as exc:
        raise InvalidInputError(f"the SciFact archive has no member {name}") from exc
    if not info.isfile() or info.size > _MAX_MEMBER_BYTES:
        raise InvalidInputError(f"{name} is not a regular file of acceptable size")
    handle = tar.extractfile(info)
    if handle is None:
        raise InvalidInputError(f"cannot read {name}")
    with handle:
        return [json.loads(line) for line in handle.read().decode("utf-8").splitlines() if line]


def load_pairs(archive: Path) -> list[ClaimPair]:
    """(claim, cited abstract) pairs of the labelled splits, with their gold label."""
    with tarfile.open(archive, "r:gz") as tar:
        corpus = {str(d["doc_id"]): d for d in _read_member(tar, _MEMBERS["corpus"])}
        splits = {s: _read_member(tar, _MEMBERS[s]) for s in ("train", "dev")}
    pairs: list[ClaimPair] = []
    for split, claims in splits.items():
        for claim in claims:
            evidence = {str(k): v for k, v in (claim.get("evidence") or {}).items()}
            for doc_id in dict.fromkeys(str(d) for d in claim.get("cited_doc_ids") or []):
                doc = corpus.get(doc_id)
                if doc is None:
                    continue
                sets = evidence.get(doc_id, [])
                labels = {s["label"] for s in sets}
                if len(labels) > 1:
                    continue  # never happens in the release; skip rather than guess
                label = labels.pop() if labels else "NEI"
                rationale = sorted({i for s in sets for i in s["sentences"]})
                pairs.append(
                    ClaimPair(
                        claim_id=int(claim["id"]),
                        split=split,
                        label=label,
                        claim=str(claim["claim"]),
                        doc_id=doc_id,
                        title=str(doc["title"]),
                        sentences=tuple(str(s) for s in doc["abstract"]),
                        rationale=tuple(rationale),
                    )
                )
    return pairs


def auroc(scores: Sequence[float] | np.ndarray, positives: Sequence[bool] | np.ndarray) -> float:
    """Area under the ROC curve (Mann-Whitney U with average ranks for ties)."""
    values = np.asarray(scores, dtype=float)
    labels = np.asarray(positives, dtype=bool)
    n_pos, n_neg = int(labels.sum()), int((~labels).sum())
    if not n_pos or not n_neg:
        return float("nan")
    order = values.argsort(kind="mergesort")
    ranks = np.empty(len(values))
    sorted_values = values[order]
    i = 0
    while i < len(values):
        j = i
        while j + 1 < len(values) and sorted_values[j + 1] == sorted_values[i]:
            j += 1
        ranks[order[i : j + 1]] = (i + j) / 2 + 1
        i = j + 1
    return float((ranks[labels].sum() - n_pos * (n_pos + 1) / 2) / (n_pos * n_neg))


def best_threshold(scores: Sequence[float], positives: Sequence[bool]) -> float:
    """The threshold (accept when score >= t) with the best balanced accuracy."""
    best_t, best_value = 0.5, -1.0
    for t in sorted(set(scores)):
        value = balanced_accuracy(scores, positives, t)
        if value > best_value:
            best_t, best_value = t, value
    return best_t


def balanced_accuracy(scores: Sequence[float], positives: Sequence[bool], t: float) -> float:
    tpr = _rate([s >= t for s, p in zip(scores, positives, strict=True) if p])
    tnr = _rate([s < t for s, p in zip(scores, positives, strict=True) if not p])
    return (tpr + tnr) / 2


def _rate(flags: Sequence[bool]) -> float:
    return sum(flags) / len(flags) if flags else float("nan")


def bootstrap_auroc_difference(
    a: Sequence[float],
    b: Sequence[float],
    positives: Sequence[bool],
    clusters: Sequence[int],
    *,
    resamples: int = 2000,
    seed: int = 13,
) -> dict[str, float]:
    """AUROC(b) - AUROC(a) with a 95% interval, resampling claims (pairs of one claim together).

    The p-value is the two-sided bootstrap share of resamples on the other side of zero.
    """
    a_arr, b_arr = np.asarray(a, dtype=float), np.asarray(b, dtype=float)
    labels = np.asarray(positives, dtype=bool)
    groups: dict[int, list[int]] = {}
    for index, cluster in enumerate(clusters):
        groups.setdefault(cluster, []).append(index)
    members = list(groups.values())
    rng = np.random.default_rng(seed)
    observed = auroc(b_arr, labels) - auroc(a_arr, labels)
    diffs = []
    for _ in range(resamples):
        picked = rng.integers(0, len(members), len(members))
        sample = np.fromiter((i for g in picked for i in members[g]), dtype=int)
        diff = auroc(b_arr[sample], labels[sample]) - auroc(a_arr[sample], labels[sample])
        if not np.isnan(diff):
            diffs.append(diff)
    values = np.asarray(diffs)
    tail = min((values <= 0).mean(), (values >= 0).mean()) if len(values) else float("nan")
    return {
        "difference": round(float(observed), 4),
        "ci_low": round(float(np.quantile(values, 0.025)), 4),
        "ci_high": round(float(np.quantile(values, 0.975)), 4),
        "p_value": float(min(1.0, 2 * tail)),
    }


@dataclass(frozen=True)
class Checker:
    """A citation check under evaluation: a name and a scoring function over pairs."""

    name: str
    premise: str  # "abstract" or "rationale"
    score: Callable[[Sequence[ClaimPair]], list[tuple[float, float | None]]]
    description: str = ""


def lexical_checker() -> Checker:
    def score(pairs: Sequence[ClaimPair]) -> list[tuple[float, float | None]]:
        return [(lexical_support(p.claim, p.premise("abstract")) or 0.0, None) for p in pairs]

    return Checker("lexical", "abstract", score, "lexical support (share of claim terms)")


def nli_checker(
    name: str, scorer: EntailmentScorer, premise: str = "abstract", description: str = ""
) -> Checker:
    def score(pairs: Sequence[ClaimPair]) -> list[tuple[float, float | None]]:
        scores = scorer.score([(p.premise(premise), p.claim) for p in pairs])
        return [(s.entailment, s.contradiction) for s in scores]

    return Checker(name, premise, score, description or f"{scorer.model} (premise: {premise})")


def evaluate(
    pairs: Sequence[ClaimPair],
    checkers: Sequence[Checker],
    *,
    baseline: str = "lexical",
    log: Callable[[str], None] = lambda _m: None,
) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    """Score every pair with every checker; returns the results and per-pair rows."""
    rows = [
        {"claim_id": p.claim_id, "doc_id": p.doc_id, "split": p.split, "label": p.label}
        for p in pairs
    ]
    results: dict[str, Any] = {}
    support_scores: dict[str, list[float]] = {}
    for checker in checkers:
        log(f"checker {checker.name}: scoring {len(pairs)} pairs")
        scored = checker.score(pairs)
        support_scores[checker.name] = [s for s, _ in scored]
        for row, (support, contra) in zip(rows, scored, strict=True):
            row[checker.name] = {"support": support, "contradiction": contra}
        results[checker.name] = _summarize(pairs, scored)
        results[checker.name]["description"] = checker.description
    dev = [i for i, p in enumerate(pairs) if p.split == "dev"]
    positives = [pairs[i].label == "SUPPORT" for i in dev]
    clusters = [pairs[i].claim_id for i in dev]
    if baseline in support_scores:
        for name, scores in support_scores.items():
            if name == baseline:
                continue
            results[name]["dev_auroc_vs_baseline"] = bootstrap_auroc_difference(
                [support_scores[baseline][i] for i in dev],
                [scores[i] for i in dev],
                positives,
                clusters,
            )
    return results, rows


def _summarize(
    pairs: Sequence[ClaimPair], scored: Sequence[tuple[float, float | None]]
) -> dict[str, Any]:
    by_split: dict[str, list[int]] = {
        s: [i for i, p in enumerate(pairs) if p.split == s] for s in ("train", "dev")
    }
    train = by_split["train"]
    threshold = best_threshold(
        [scored[i][0] for i in train], [pairs[i].label == "SUPPORT" for i in train]
    )
    summary: dict[str, Any] = {"threshold": round(threshold, 4)}
    for split, index in by_split.items():
        support = [scored[i][0] for i in index]
        positives = [pairs[i].label == "SUPPORT" for i in index]
        accepted = {
            label: _rate([scored[i][0] >= threshold for i in index if pairs[i].label == label])
            for label in LABELS
        }
        part: dict[str, Any] = {
            "pairs": {label: sum(1 for i in index if pairs[i].label == label) for label in LABELS},
            "supported_auroc": round(auroc(support, positives), 4),
            "balanced_accuracy": round(balanced_accuracy(support, positives, threshold), 4),
            "accepted": {label: round(rate, 4) for label, rate in accepted.items()},
        }
        contra_index = [i for i in index if pairs[i].label in ("SUPPORT", "CONTRADICT")]
        if contra_index and all(scored[i][1] is not None for i in contra_index):
            part["contradiction_auroc"] = round(
                auroc(
                    [float(scored[i][1] or 0.0) for i in contra_index],
                    [pairs[i].label == "CONTRADICT" for i in contra_index],
                ),
                4,
            )
        if threshold != 0.5 and all(s[1] is not None for s in scored):
            part["balanced_accuracy_at_0.5"] = round(balanced_accuracy(support, positives, 0.5), 4)
        summary[split] = part
    return summary


def render(manifest: dict[str, Any], results: dict[str, Any], baseline: str = "lexical") -> str:
    lines = [
        "# Citation checking on SciFact claims",
        "",
        f"- Pairs (claim, cited abstract): {manifest['pairs']['train']} train, "
        f"{manifest['pairs']['dev']} dev (SUPPORT / CONTRADICT / NEI: "
        f"{manifest['labels']['dev']['SUPPORT']} / {manifest['labels']['dev']['CONTRADICT']} / "
        f"{manifest['labels']['dev']['NEI']} on dev)",
        f"- Started: {manifest['started_at']}",
        "",
        "Dev split; thresholds chosen on train (best balanced accuracy).",
        "",
        "| Checker | Supported AUROC | vs lexical [95% interval] | p | Threshold "
        "| SUPPORT accepted | CONTRADICT flagged | NEI flagged | Balanced acc. "
        "| Contradiction AUROC |",
        "|---|---:|---|---:|---:|---:|---:|---:|---:|---:|",
    ]
    for name, r in results.items():
        dev = r["dev"]
        versus = r.get("dev_auroc_vs_baseline")
        versus_cell = (
            f"{versus['difference']:+.3f} [{versus['ci_low']:+.3f}, {versus['ci_high']:+.3f}]"
            if versus
            else "-"
        )
        p_cell = format_p(versus["p_value"]) if versus else "-"
        accepted = dev["accepted"]
        contra = dev.get("contradiction_auroc")
        lines.append(
            f"| {name} | {dev['supported_auroc']:.3f} | {versus_cell} | {p_cell} "
            f"| {r['threshold']:.3f} | {accepted['SUPPORT']:.3f} "
            f"| {1 - accepted['CONTRADICT']:.3f} | {1 - accepted['NEI']:.3f} "
            f"| {dev['balanced_accuracy']:.3f} | {'-' if contra is None else f'{contra:.3f}'} |"
        )
    lines += [
        "",
        "Supported AUROC: SUPPORT pairs against CONTRADICT and NEI pairs, by the checker's "
        "support score (lexical support, or entailment probability). Interval: bootstrap over "
        "claims (2,000 resamples); p: two-sided bootstrap. Flagged: share scored below the "
        "threshold. Contradiction AUROC: CONTRADICT against SUPPORT pairs by contradiction "
        "probability.",
        "",
        "Checkers:",
        "",
        *(f"- `{name}`: {r['description']}" for name, r in results.items()),
        "",
    ]
    return "\n".join(lines)


def label_counts(pairs: Sequence[ClaimPair]) -> dict[str, dict[str, int]]:
    return {
        split: {
            label: sum(1 for p in pairs if p.split == split and p.label == label)
            for label in LABELS
        }
        for split in ("train", "dev")
    }
