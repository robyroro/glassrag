"""Answer scoring shared by the benchmark runner and live evaluation.

:func:`answer_record` scores one answer and :func:`summarize_answers` aggregates records. A record
holds every field the summary needs, so a summary can be recomputed from stored records.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from typing import Any

from rag_engine.core.models import Answer, AnswerStatus
from rag_engine.evaluation.metrics import answer_contains, exact_match, token_f1

LOW_SUPPORT = 0.5
_ABSTAINED = AnswerStatus.ABSTAINED.value
_UNSUPPORTED = AnswerStatus.UNSUPPORTED.value


def answer_record(answer: Answer, *, answerable: bool, references: Sequence[str]) -> dict[str, Any]:
    """Score one answer.

    An abstention on an answerable question scores 0 on the accuracy metrics, so declining to
    answer is never rewarded.
    """
    generation = answer.generation
    record: dict[str, Any] = {
        "status": answer.status.value,
        "text": answer.text,
        "answerable": answerable,
        "valid_citations": len(answer.citations),
        "invalid_citations": len(answer.invalid_citation_markers),
        "context_tokens": answer.context.token_count,
        "citation_lexical_support": [
            c.lexical_support for c in answer.citations if c.lexical_support is not None
        ],
        "citation_entailed": [c.entailed for c in answer.citations if c.entailed is not None],
        "prompt_tokens": (generation.usage.prompt_tokens or 0) if generation else 0,
        "completion_tokens": (generation.usage.completion_tokens or 0) if generation else 0,
        "generation_latency_ms": generation.latency_ms if generation else None,
    }
    if answer.answerability is not None:
        record["answerability_answerable"] = answer.answerability.answerable
        record["answerability_latency_ms"] = answer.answerability.latency_ms
    if answerable and references:
        text = "" if answer.status is AnswerStatus.ABSTAINED else answer.text
        record["exact_match"] = exact_match(text, references)
        record["token_f1"] = token_f1(text, references)
        record["contains_answer"] = answer_contains(text, references)
    return record


def _ratio(numerator: float, denominator: float) -> float | None:
    return round(numerator / denominator, 4) if denominator else None


def _mean(records: Sequence[Mapping[str, Any]], key: str) -> float | None:
    return _ratio(sum(r[key] for r in records), len(records))


def _with_status(records: Sequence[Mapping[str, Any]], status: str) -> int:
    return sum(1 for r in records if r["status"] == status)


def summarize_answers(records: Sequence[Mapping[str, Any]]) -> dict[str, Any]:
    """Aggregate answer records into the metrics reported by benchmarks and live runs.

    Every record needs ``status``, ``answerable``, ``valid_citations``, ``invalid_citations``,
    ``context_tokens``, ``citation_lexical_support``, ``prompt_tokens`` and ``completion_tokens``.
    ``citation_entailed`` (flags of citations checked by an entailment model) is optional.
    ``exact_match``, ``token_f1`` and ``contains_answer`` are present together, and only for
    answerable questions that have references; the accuracy metrics average over those records.
    """
    answerable = [r for r in records if r["answerable"]]
    unanswerable = [r for r in records if not r["answerable"]]
    scored = [r for r in answerable if "exact_match" in r]
    answered_scored = [r for r in scored if r["status"] != _ABSTAINED]
    supports = [s for r in records for s in r["citation_lexical_support"]]
    entailed = [e for r in records for e in r.get("citation_entailed", [])]
    valid = sum(r["valid_citations"] for r in records)
    cited = valid + sum(r["invalid_citations"] for r in records)
    return {
        "answers": len(records),
        "answerable": len(answerable),
        "unanswerable": len(unanswerable),
        "scored_answers": len(scored),
        "exact_match": _mean(scored, "exact_match"),
        "token_f1": _mean(scored, "token_f1"),
        "contains_answer": _mean(scored, "contains_answer"),
        "contains_answer_when_answered": _mean(answered_scored, "contains_answer"),
        "citation_validity": _ratio(valid, cited),
        "mean_citation_lexical_support": _ratio(sum(supports), len(supports)),
        "low_support_citation_rate": _ratio(
            sum(1 for s in supports if s < LOW_SUPPORT), len(supports)
        ),
        "entailed_citation_rate": _ratio(sum(entailed), len(entailed)),
        "unsupported_rate": _ratio(_with_status(answerable, _UNSUPPORTED), len(answerable)),
        "false_abstention_rate": _ratio(_with_status(answerable, _ABSTAINED), len(answerable)),
        "correct_abstention_rate": _ratio(
            _with_status(unanswerable, _ABSTAINED), len(unanswerable)
        ),
        "mean_context_tokens": _mean(records, "context_tokens"),
        "prompt_tokens": sum(r["prompt_tokens"] for r in records),
        "completion_tokens": sum(r["completion_tokens"] for r in records),
    }
