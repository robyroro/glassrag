"""Evaluation datasets in the BEIR layout.

A dataset directory contains::

    corpus.jsonl      {"_id": ..., "title": ..., "text": ..., "metadata": {...}}
    queries.jsonl     {"_id": ..., "text": ..., "answers": [...], "answerable": true,
                       "evidence": [["passage", ...], ...]}
    qrels/<split>.tsv query-id <TAB> corpus-id <TAB> score   (first line is a header)

``answers`` and ``answerable`` are optional extensions used for answer-level evaluation. Queries
without relevance judgments are kept only if they are explicitly marked ``answerable: false``.

Two further optional extensions serve passage-level evaluation of long documents: a corpus record
may set ``"format"`` (``"txt"``, the default, ``"md"`` or ``"html"``) so that structure such as
headings is parsed, and a query may list ``evidence``: for each annotator, the passages of the
judged document that answer it (verbatim text). A flat list of strings is one annotator.
"""

from __future__ import annotations

import csv
import hashlib
import json
import random
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Any

from rag_engine.core.errors import InvalidInputError

CORPUS_FORMATS = frozenset({"txt", "md", "html"})


@dataclass(frozen=True)
class CorpusDocument:
    id: str
    title: str
    text: str
    metadata: dict[str, Any] = field(default_factory=dict)
    format: str = "txt"


@dataclass(frozen=True)
class EvalQuery:
    id: str
    text: str
    answers: tuple[str, ...] = ()
    answerable: bool = True
    metadata: dict[str, Any] = field(default_factory=dict)
    evidence: tuple[tuple[str, ...], ...] = ()


def _evidence(value: Any, where: str) -> tuple[tuple[str, ...], ...]:
    if not value:
        return ()
    if not isinstance(value, list):
        raise InvalidInputError(f"{where}: 'evidence' must be a list")
    if all(isinstance(v, str) for v in value):
        value = [value]
    sets = []
    for annotator in value:
        if not isinstance(annotator, list) or not all(isinstance(v, str) for v in annotator):
            raise InvalidInputError(f"{where}: 'evidence' must be a list of lists of strings")
        passages = tuple(v for v in annotator if v.strip())
        if passages:
            sets.append(passages)
    return tuple(sets)


@dataclass(frozen=True)
class EvalDataset:
    name: str
    path: Path
    split: str
    corpus: tuple[CorpusDocument, ...]
    queries: tuple[EvalQuery, ...]
    qrels: dict[str, dict[str, int]]
    fingerprint: str

    def truncate_queries(self, max_chars: int) -> tuple[EvalDataset, int]:
        """Queries longer than ``max_chars`` cut at the last space before it, and how many were."""
        queries = []
        cut = 0
        for query in self.queries:
            if len(query.text) > max_chars:
                head = query.text[:max_chars]
                text = head.rsplit(None, 1)[0] if " " in head.strip() else head
                query = replace(query, text=text.rstrip())  # noqa: PLW2901
                cut += 1
            queries.append(query)
        return replace(self, queries=tuple(queries)), cut

    def sample(self, max_queries: int, seed: int, unanswerable: int | None = None) -> EvalDataset:
        """A reproducible sample of ``max_queries`` queries.

        Without unanswerable queries every query is equally likely. With some, the sample is
        stratified: ``unanswerable`` of them (default: their share of the dataset, rounded) and
        the rest answerable, each drawn at random.
        """
        if max_queries <= 0 or max_queries >= len(self.queries):
            return self
        rng = random.Random(seed)  # noqa: S311 - reproducible sampling, not security
        no_answer = [i for i, q in enumerate(self.queries) if not q.answerable]
        if not no_answer:
            chosen = sorted(rng.sample(range(len(self.queries)), max_queries))
        else:
            answer = [i for i, q in enumerate(self.queries) if q.answerable]
            wanted = (
                round(max_queries * len(no_answer) / len(self.queries))
                if unanswerable is None
                else unanswerable
            )
            take_no = min(wanted, len(no_answer), max_queries)
            take_yes = min(max_queries - take_no, len(answer))
            chosen = sorted(rng.sample(answer, take_yes) + rng.sample(no_answer, take_no))
        return EvalDataset(
            name=self.name,
            path=self.path,
            split=self.split,
            corpus=self.corpus,
            queries=tuple(self.queries[i] for i in chosen),
            qrels=self.qrels,
            fingerprint=self.fingerprint,
        )


def _read_jsonl(path: Path) -> list[dict[str, Any]]:
    records = []
    with path.open(encoding="utf-8") as handle:
        for number, line in enumerate(handle, start=1):
            if line.strip():
                try:
                    records.append(json.loads(line))
                except ValueError as exc:
                    raise InvalidInputError(f"{path.name}:{number}: invalid JSON") from exc
    return records


def dataset_files(root: Path, split: str) -> tuple[Path, Path, Path]:
    """The three files of a BEIR-layout dataset; raises if one is missing."""
    files = (root / "corpus.jsonl", root / "queries.jsonl", root / "qrels" / f"{split}.tsv")
    for required in files:
        if not required.is_file():
            raise InvalidInputError(f"dataset file missing: {required}")
    return files


def fingerprint(path: str | Path, split: str = "test") -> str:
    """SHA-256 over the corpus, queries and qrels files, in that order (streamed)."""
    digest = hashlib.sha256()
    for file in dataset_files(Path(path), split):
        with file.open("rb") as handle:
            while block := handle.read(1 << 20):
                digest.update(block)
    return digest.hexdigest()


def load_beir(path: str | Path, split: str = "test") -> EvalDataset:
    root = Path(path)
    corpus_file, queries_file, qrels_file = dataset_files(root, split)

    corpus_records = []
    for r in _read_jsonl(corpus_file):
        fmt = str(r.get("format") or "txt")
        if fmt not in CORPUS_FORMATS:
            raise InvalidInputError(f"corpus document {r.get('_id')}: unknown format '{fmt}'")
        corpus_records.append(
            CorpusDocument(
                id=str(r["_id"]),
                title=str(r.get("title") or ""),
                text=str(r.get("text") or ""),
                metadata=dict(r.get("metadata") or {}),
                format=fmt,
            )
        )
    corpus = tuple(corpus_records)
    qrels: dict[str, dict[str, int]] = {}
    with qrels_file.open(encoding="utf-8", newline="") as handle:
        reader = csv.reader(handle, delimiter="\t")
        next(reader, None)
        for row in reader:
            if len(row) >= 3:
                qrels.setdefault(row[0], {})[row[1]] = int(row[2])

    queries = []
    for r in _read_jsonl(queries_file):
        qid = str(r["_id"])
        answerable = bool(r.get("answerable", True))
        if qid not in qrels and answerable:
            continue  # BEIR ships queries for all splits in one file
        queries.append(
            EvalQuery(
                id=qid,
                text=str(r["text"]),
                answers=tuple(str(a) for a in r.get("answers") or ()),
                answerable=answerable,
                metadata=dict(r.get("metadata") or {}),
                evidence=_evidence(r.get("evidence"), f"query {qid}"),
            )
        )
    return EvalDataset(
        name=root.name,
        path=root,
        split=split,
        corpus=corpus,
        queries=tuple(queries),
        qrels=qrels,
        fingerprint=fingerprint(root, split),
    )
