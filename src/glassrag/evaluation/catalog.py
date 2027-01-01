"""Catalog of public retrieval datasets used by the benchmark suite.

Each entry pins the files to download (HTTPS URL, byte size, SHA-256) and the fingerprint of the
converted dataset (the SHA-256 that :func:`glassrag.evaluation.datasets.load_beir` computes over
``corpus.jsonl``, ``queries.jsonl`` and ``qrels/<split>.tsv``). A report whose dataset fingerprint
equals the catalog's was computed on exactly these bytes.

The hashes were measured when the entries were added (2026-12-03). Hugging Face URLs are pinned to
a commit; the BEIR archives are served from a fixed path and verified by hash only.

Licenses differ per dataset and some are non-commercial: the ``license`` field is a summary, not
legal advice. Check the source before using or publishing results.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Any, Literal

MANIFEST_NAME = "dataset.json"

_BEIR = "https://public.ukp.informatik.tu-darmstadt.de/thakur/BEIR/datasets"
_MIRACL_REV = "5be20db9509754dadad47689368639fcec739c00"
_MIRACL = f"https://huggingface.co/datasets/miracl/miracl/resolve/{_MIRACL_REV}"
_MIRACL_CORPUS_REV = "d921ec7e349ce0d28daf30b2da9da5ee698bef0d"
_MIRACL_CORPUS = (
    f"https://huggingface.co/datasets/miracl/miracl-corpus/resolve/{_MIRACL_CORPUS_REV}"
)

_BEIR_CITATION = (
    "Thakur et al., BEIR: A Heterogeneous Benchmark for Zero-shot Evaluation of Information "
    "Retrieval Models, NeurIPS Datasets and Benchmarks 2021"
)
_MIRACL_CITATION = (
    "Zhang et al., MIRACL: A Multilingual Retrieval Dataset Covering 18 Diverse Languages, "
    "TACL 2023"
)
_MIRACL_LICENSE = "Apache-2.0 (topics, judgments); passages from Wikipedia, CC BY-SA 3.0"


@dataclass(frozen=True)
class SourceFile:
    """One file to download. ``role`` tells the converter what it holds."""

    url: str
    sha256: str
    size: int
    role: Literal[
        "beir_zip",
        "miracl_corpus",
        "miracl_topics",
        "miracl_qrels",
        "qasper_tgz",
        "scifact_claims",
        "hotpotqa_json",
        "musique_jsonl",
        "2wiki_json",
    ]
    member: str | None = None  # the archive member to read, for archives with several files

    @property
    def filename(self) -> str:
        """Local name: content-addressed, since different datasets ship files of the same name."""
        return f"{self.sha256[:12]}-{self.url.rsplit('/', maxsplit=1)[-1]}"


@dataclass(frozen=True)
class DatasetSpec:
    name: str
    title: str
    task: str
    language: str
    split: str
    documents: int
    queries: int
    fingerprint: str
    license: str
    citation: str
    homepage: str
    files: tuple[SourceFile, ...]
    ignore_identical_ids: bool = False
    # Keep questions every annotator marked unanswerable (answerable: false), for answer metrics.
    unanswerable_queries: bool = False

    def as_dict(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "title": self.title,
            "task": self.task,
            "language": self.language,
            "split": self.split,
            "documents": self.documents,
            "queries": self.queries,
            "fingerprint": self.fingerprint,
            "license": self.license,
            "citation": self.citation,
            "homepage": self.homepage,
            "ignore_identical_ids": self.ignore_identical_ids,
            **({"unanswerable_queries": True} if self.unanswerable_queries else {}),
            "files": [
                {"url": f.url, "sha256": f.sha256, "size": f.size, "role": f.role}
                | ({"member": f.member} if f.member else {})
                for f in self.files
            ],
        }


def _beir(
    name: str,
    *,
    title: str,
    task: str,
    documents: int,
    queries: int,
    sha256: str,
    size: int,
    fingerprint: str,
    license: str,
    citation: str,
    homepage: str,
    ignore_identical_ids: bool = False,
) -> DatasetSpec:
    return DatasetSpec(
        name=name,
        title=title,
        task=task,
        language="en",
        split="test",
        documents=documents,
        queries=queries,
        fingerprint=fingerprint,
        license=license,
        citation=f"{citation}; via {_BEIR_CITATION}",
        homepage=homepage,
        files=(SourceFile(f"{_BEIR}/{name}.zip", sha256, size, "beir_zip"),),
        ignore_identical_ids=ignore_identical_ids,
    )


def _miracl(
    language: str,
    *,
    title: str,
    documents: int,
    queries: int,
    corpus: tuple[str, int],
    topics: tuple[str, int],
    qrels: tuple[str, int],
    fingerprint: str,
) -> DatasetSpec:
    base = f"miracl-v1.0-{language}"
    return DatasetSpec(
        name=f"miracl-{language}",
        title=title,
        task="Wikipedia passage retrieval for native-speaker questions",
        language=language,
        split="dev",
        documents=documents,
        queries=queries,
        fingerprint=fingerprint,
        license=_MIRACL_LICENSE,
        citation=_MIRACL_CITATION,
        homepage="https://project-miracl.github.io/",
        files=(
            SourceFile(
                f"{_MIRACL_CORPUS}/miracl-corpus-v1.0-{language}/docs-0.jsonl.gz",
                *corpus,
                "miracl_corpus",
            ),
            SourceFile(f"{_MIRACL}/{base}/topics/topics.{base}-dev.tsv", *topics, "miracl_topics"),
            SourceFile(f"{_MIRACL}/{base}/qrels/qrels.{base}-dev.tsv", *qrels, "miracl_qrels"),
        ),
    )


_QASPER = DatasetSpec(
    name="qasper",
    title="Qasper (passage-level)",
    task="questions about NLP papers, answered from evidence paragraphs of the full text",
    language="en",
    split="test",
    documents=416,
    queries=1310,
    fingerprint="b318bd7499b41df6a669f0f63b0b0d37d638f281054776b32af8f635f687b46f",
    license="CC BY 4.0",
    citation=(
        "Dasigi et al., A Dataset of Information-Seeking Questions and Answers Anchored in "
        "Research Papers, NAACL 2021"
    ),
    homepage="https://allenai.org/data/qasper",
    files=(
        SourceFile(
            "https://qasper-dataset.s3.us-west-2.amazonaws.com/qasper-test-and-evaluator-v0.3.tgz",
            "72a52a41193e2838b8074f80ac074b94f956b84886c36a61c58a7df4171bdd72",
            3865061,
            "qasper_tgz",
            member="qasper-test-v0.3.json",
        ),
    ),
)

_QASPER_QA = replace(
    _QASPER,
    name="qasper-qa",
    title="Qasper (answers, with unanswerable questions)",
    task="questions about NLP papers, answered from the paper or declined when it has no answer",
    queries=1389,
    fingerprint="96ac7cc9ee0664140303fe6db1e9adfaaf80bbe62fc028278795dafdcdded0a1",
    unanswerable_queries=True,
)

# The dev split of the same release, for tuning answer behaviour (prompts, abstention thresholds)
# without looking at the test questions.
_QASPER_QA_DEV = replace(
    _QASPER_QA,
    name="qasper-qa-dev",
    title="Qasper dev (answers, with unanswerable questions)",
    split="dev",
    documents=281,
    queries=952,
    fingerprint="a8fad8280c33754995a600df52ce32b3e0ac1834745891ba24de496ceb52d7a2",
    files=(
        SourceFile(
            "https://qasper-dataset.s3.us-west-2.amazonaws.com/qasper-train-dev-v0.3.tgz",
            "a28fdf966db827bcee3d873107d6b6669864fb7ca8fbf73a192f5e39191bdb5a",
            10835856,
            "qasper_tgz",
            member="qasper-dev-v0.3.json",
        ),
    ),
)

# The original host (curtis.ml.cmu.edu) serves the file over plain HTTP only, which the fetcher
# refuses; this Hugging Face mirror is pinned to a commit and verified by hash. Its conversion
# matches the published dev set: 7,405 questions, two supporting paragraphs each.
_HOTPOTQA_REV = "7e54db4656209750ff487f6fdf8e39a66dba136b"
_HOTPOTQA = DatasetSpec(
    name="hotpotqa",
    title="HotpotQA (distractor dev, pooled)",
    task="multi-hop questions over the pooled context paragraphs of all dev questions",
    language="en",
    split="dev",
    documents=66635,
    queries=7405,
    fingerprint="86f4099d1d61917bbcdfcaaa19c67c9f1151b652ced81aa822d3da8100ef7fa0",
    license="CC BY-SA 4.0",
    citation=(
        "Yang et al., HotpotQA: A Dataset for Diverse, Explainable Multi-hop Question "
        "Answering, EMNLP 2018"
    ),
    homepage="https://hotpotqa.github.io/",
    files=(
        SourceFile(
            "https://huggingface.co/datasets/namlh2004/hotpotqa/resolve/"
            f"{_HOTPOTQA_REV}/hotpot_dev_distractor_v1.json",
            "e3da074df24e8369009918aa5cdbdd254dadcde4c63f7569d36afd6f2268caa8",
            61065698,
            "hotpotqa_json",
        ),
    ),
)

# MuSiQue's authors distribute it from Google Drive, which has no stable file URL; this Hugging
# Face mirror is pinned to a commit and verified by hash (a second, independent mirror,
# bdsaglam/musique, holds a byte-identical file). 2,417 questions, all answerable, with 2-4
# supporting paragraphs among 20 per question.
_MUSIQUE_REV = "c8f4f8c9465fb69d31a8eae894c3fd509c4ca321"
_MUSIQUE = DatasetSpec(
    name="musique",
    title="MuSiQue-Ans (dev, pooled)",
    task="2- to 4-hop questions over the pooled paragraphs of all dev questions",
    language="en",
    split="dev",
    documents=21100,
    queries=2417,
    fingerprint="111d6236ec9c2172b6490733eb6ca06506b444e003b95ca57180ea08987725ca",
    license="CC BY 4.0",
    citation=(
        "Trivedi et al., MuSiQue: Multihop Questions via Single-hop Question Composition, TACL 2022"
    ),
    homepage="https://github.com/StonyBrookNLP/musique",
    files=(
        SourceFile(
            "https://huggingface.co/datasets/dgslibisey/MuSiQue/resolve/"
            f"{_MUSIQUE_REV}/musique_ans_v1.0_dev.jsonl",
            "15fa63794d18a94ce12411aca6e2327e65b6e83b0b1490efab3f1962e48abf3b",
            30439728,
            "musique_jsonl",
        ),
    ),
)

# The authors distribute 2WikiMultihopQA as a 259 MB Dropbox archive of all splits; this Hugging
# Face mirror of its dev.json is pinned to a commit and verified by hash. Size and CRC-32 equal
# those of dev.json in the authors' latest archive (data_ids_april7.zip). 12,576 questions, with
# four supporting paragraphs for bridge_comparison questions and two for the other types.
_2WIKI_REV = "f4f0d7e4ae275d9281e90c46c93e66d6cdda3674"
_2WIKI = DatasetSpec(
    name="2wikimultihopqa",
    title="2WikiMultihopQA (dev, pooled)",
    task="multi-hop questions over the pooled context paragraphs of all dev questions",
    language="en",
    split="dev",
    documents=54957,
    queries=12576,
    fingerprint="aeb9be99fb954556390afe5a51a4c3ef386dde32876b7ef8fc37ebc8ff62528a",
    license="Apache-2.0 (official repository); paragraphs from Wikipedia, CC BY-SA",
    citation=(
        "Ho et al., Constructing A Multi-hop QA Dataset for Comprehensive Evaluation of "
        "Reasoning Steps, COLING 2020"
    ),
    homepage="https://github.com/Alab-NII/2wikimultihop",
    files=(
        SourceFile(
            "https://huggingface.co/datasets/kamelliao/2wikimultihopqa/resolve/"
            f"{_2WIKI_REV}/data/dev.json",
            "79f77ae104088ea8e25b1a65dbece768d45771194663bc5660ec9a98070dadf5",
            57614142,
            "2wiki_json",
        ),
    ),
)

CATALOG: dict[str, DatasetSpec] = {
    spec.name: spec
    for spec in (
        _beir(
            "scifact",
            title="SciFact",
            task="scientific claim to evidence abstracts",
            documents=5183,
            queries=300,
            sha256="536e14446a0ba56ed1398ab1055f39fe852686ecad24a6306c80c490fa8e0165",
            size=2816079,
            fingerprint="3a716c7a1d9c379f902db616a0a9bc722a8eec2b3de4fed611844da69104eaf3",
            license="CC BY-NC 2.0 (non-commercial)",
            citation="Wadden et al., Fact or Fiction: Verifying Scientific Claims, EMNLP 2020",
            homepage="https://github.com/allenai/scifact",
        ),
        _beir(
            "nfcorpus",
            title="NFCorpus",
            task="nutrition and health questions to medical papers (graded)",
            documents=3633,
            queries=323,
            sha256="efe5be03f8c5b86a5870102d0599d227c8c6e2484328e68c6522560385671b0b",
            size=2448432,
            fingerprint="f2ba9ab93e19cf3caa31709bbb117b741926292cd3523e7a3a991c28bed7bd07",
            license="CC BY-SA 4.0 as redistributed by BEIR; check the original terms",
            citation=(
                "Boteva et al., A Full-Text Learning to Rank Dataset for Medical Information "
                "Retrieval, ECIR 2016"
            ),
            homepage="https://www.cl.uni-heidelberg.de/statnlpgroup/nfcorpus/",
        ),
        _beir(
            "arguana",
            title="ArguAna",
            task="argument to its best counter-argument",
            documents=8674,
            queries=1406,
            sha256="cfdf79adce27a401b3cd3ea267903134dbfab2c6afeb95d7fe5724a00bf7557b",
            size=3773617,
            fingerprint="ba630382560b7b7e10d4f3e85dcf3e23a991795a29a11cb2ae48af4e22cbbdb7",
            license="CC BY-SA 4.0 as redistributed by BEIR; check the original terms",
            citation=(
                "Wachsmuth et al., Retrieval of the Best Counterargument without Prior Topic "
                "Knowledge, ACL 2018"
            ),
            homepage="https://webis.de/data/arguana-counterargs.html",
            ignore_identical_ids=True,
        ),
        _beir(
            "scidocs",
            title="SCIDOCS",
            task="paper title to papers it cites",
            documents=25657,
            queries=1000,
            sha256="96640201687767c9b1fcc5af7a80b90fb325b37fa25329c2586c25edcfa17ef1",
            size=142471588,
            fingerprint="529e80371c81aca69af4ab9d63bbdbcb18e2f0b283cf65f7d41723259db23999",
            license="CC BY 4.0",
            citation=(
                "Cohan et al., SPECTER: Document-level Representation Learning using "
                "Citation-informed Transformers, ACL 2020"
            ),
            homepage="https://github.com/allenai/scidocs",
        ),
        _miracl(
            "sw",
            title="MIRACL Swahili",
            documents=131924,
            queries=482,
            corpus=("1a604a6571cd74061ba2778082bfff7eddc734c9076e11c5bad04125a39fd246", 10199394),
            topics=("15cde3f614cb75b3106fb4606a16162140ee157da22c4a57aae756571788b722", 21465),
            qrels=("a1e6438ac732dabd9a24fd5c8dfc0c64168aea81ff477d8b1986fde5ad193a63", 89581),
            fingerprint="e7419730b9d4ce96cfe2f00bce7e97171a25a3082a252d941a58f60c0e22a9e4",
        ),
        _miracl(
            "yo",
            title="MIRACL Yoruba",
            documents=49043,
            queries=119,
            corpus=("8c9e50d58dfec919a8cc908dfc377baa83f9d0425079e734cd4d3d09f1929c8a", 3022542),
            topics=("b24558e43e1965d5cfe7440a5bf3bf66d70529474ff76e64bfa72026129b2d2e", 5983),
            qrels=("39a219ef0b593f6056e4ad1d65b9c03345730efa5107f0abd4a4a44ef2f6f0d2", 24820),
            fingerprint="8e9441e70d9bcfc8dfffaa071a9b1a0b94089cb98b246f407d09dbda12149639",
        ),
        _QASPER,
        _QASPER_QA,
        _QASPER_QA_DEV,
        _HOTPOTQA,
        _MUSIQUE,
        _2WIKI,
    )
}


def read_manifest(directory: Path) -> dict[str, Any] | None:
    """The ``dataset.json`` written by ``benchmark datasets fetch``, if present and readable."""
    try:
        data = json.loads((directory / MANIFEST_NAME).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return data if isinstance(data, dict) else None


def catalog_entry_for(directory: Path) -> DatasetSpec | None:
    """The catalog entry a dataset directory claims to be (by manifest name, else folder name)."""
    manifest = read_manifest(directory) or {}
    name = manifest.get("name") or directory.name
    return CATALOG.get(str(name))


def catalog_check(directory: Path, split: str, fingerprint: str) -> dict[str, Any] | None:
    """Compare a loaded dataset with its catalog entry; ``None`` when it has no entry."""
    spec = catalog_entry_for(directory)
    if spec is None:
        return None
    return {
        "name": spec.name,
        "expected_fingerprint": spec.fingerprint,
        "expected_split": spec.split,
        "matches": spec.fingerprint == fingerprint and spec.split == split,
    }
