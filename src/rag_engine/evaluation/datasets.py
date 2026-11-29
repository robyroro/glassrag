"""Evaluation datasets in the BEIR layout.

A dataset directory contains::

    corpus.jsonl      {"_id": ..., "title": ..., "text": ..., "metadata": {...}}
    queries.jsonl     {"_id": ..., "text": ..., "answers": [...], "answerable": true}
    qrels/<split>.tsv query-id <TAB> corpus-id <TAB> score   (first line is a header)

``answers`` and ``answerable`` are optional extensions used for answer-level evaluation. Queries
without relevance judgments are kept only if they are explicitly marked ``answerable: false``.
"""

from __future__ import annotations

import csv
import hashlib
import json
import random
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from rag_engine.core.errors import InvalidInputError


@dataclass(frozen=True)
class CorpusDocument:
    id: str
    title: str
    text: str
    metadata: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class EvalQuery:
    id: str
    text: str
    answers: tuple[str, ...] = ()
    answerable: bool = True
    metadata: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class EvalDataset:
    name: str
    path: Path
    split: str
    corpus: tuple[CorpusDocument, ...]
    queries: tuple[EvalQuery, ...]
    qrels: dict[str, dict[str, int]]
    fingerprint: str

    def sample(self, max_queries: int, seed: int) -> EvalDataset:
        if max_queries <= 0 or max_queries >= len(self.queries):
            return self
        rng = random.Random(seed)  # noqa: S311 - reproducible sampling, not security
        chosen = sorted(rng.sample(range(len(self.queries)), max_queries))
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


def load_beir(path: str | Path, split: str = "test") -> EvalDataset:
    root = Path(path)
    corpus_file, queries_file = root / "corpus.jsonl", root / "queries.jsonl"
    qrels_file = root / "qrels" / f"{split}.tsv"
    for required in (corpus_file, queries_file, qrels_file):
        if not required.is_file():
            raise InvalidInputError(f"dataset file missing: {required}")

    digest = hashlib.sha256()
    for file in (corpus_file, queries_file, qrels_file):
        digest.update(file.read_bytes())

    corpus = tuple(
        CorpusDocument(
            id=str(r["_id"]),
            title=str(r.get("title") or ""),
            text=str(r.get("text") or ""),
            metadata=dict(r.get("metadata") or {}),
        )
        for r in _read_jsonl(corpus_file)
    )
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
            )
        )
    return EvalDataset(
        name=root.name,
        path=root,
        split=split,
        corpus=corpus,
        queries=tuple(queries),
        qrels=qrels,
        fingerprint=digest.hexdigest(),
    )
