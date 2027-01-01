from __future__ import annotations

import gzip
import hashlib
import io
import json
import re
import zipfile
from dataclasses import replace
from pathlib import Path
from typing import Any

import httpx
import pytest

from glassrag.evaluation.catalog import (
    CATALOG,
    MANIFEST_NAME,
    DatasetSpec,
    SourceFile,
    catalog_check,
)
from glassrag.evaluation.datasets import fingerprint, load_beir
from glassrag.evaluation.fetch import FetchError, dataset_status, fetch_dataset

CORPUS = (
    b'{"_id": "d1", "title": "One", "text": "first"}\n{"_id": "d2", "title": "", "text": "x"}\n'
)
QUERIES = b'{"_id": "q1", "text": "first?"}\n{"_id": "q2", "text": "unjudged"}\n'
QRELS = b"query-id\tcorpus-id\tscore\nq1\td1\t1\n"


def _zip(members: dict[str, bytes]) -> bytes:
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as zf:
        for name, data in members.items():
            zf.writestr(name, data)
    return buffer.getvalue()


def _source(url: str, data: bytes, role: str) -> SourceFile:
    return SourceFile(url, hashlib.sha256(data).hexdigest(), len(data), role)  # type: ignore[arg-type]


def _spec(
    name: str, files: tuple[SourceFile, ...], *, split: str = "test", fp: str = ""
) -> DatasetSpec:
    return DatasetSpec(
        name=name,
        title=name,
        task="t",
        language="en",
        split=split,
        documents=2,
        queries=1,
        fingerprint=fp,
        license="test",
        citation="test",
        homepage="https://example.org",
        files=files,
    )


class Server:
    def __init__(self, files: dict[str, bytes]) -> None:
        self.files = files
        self.requests: list[str] = []

    def client(self) -> httpx.Client:
        def handler(request: httpx.Request) -> httpx.Response:
            self.requests.append(str(request.url))
            data = self.files.get(str(request.url))
            return httpx.Response(200, content=data) if data is not None else httpx.Response(404)

        return httpx.Client(transport=httpx.MockTransport(handler))


def _beir_spec(tmp_path: Path, extra: dict[str, bytes] | None = None) -> tuple[DatasetSpec, Server]:
    archive = _zip(
        {
            "toy/corpus.jsonl": CORPUS,
            "toy/queries.jsonl": QUERIES,
            "toy/qrels/test.tsv": QRELS,
            **(extra or {}),
        }
    )
    url = "https://example.org/toy.zip"
    reference = tmp_path / "reference"
    (reference / "qrels").mkdir(parents=True)
    (reference / "corpus.jsonl").write_bytes(CORPUS)
    (reference / "queries.jsonl").write_bytes(QUERIES)
    (reference / "qrels" / "test.tsv").write_bytes(QRELS)
    spec = _spec("toy", (_source(url, archive, "beir_zip"),), fp=fingerprint(reference))
    return spec, Server({url: archive})


def test_catalog_entries_are_well_formed() -> None:
    assert set(CATALOG) == {
        "scifact",
        "nfcorpus",
        "arguana",
        "scidocs",
        "miracl-sw",
        "miracl-yo",
        "qasper",
        "qasper-qa",
        "qasper-qa-dev",
        "hotpotqa",
        "musique",
        "2wikimultihopqa",
    }
    filenames = set()
    sources = set()
    for name, spec in CATALOG.items():
        assert spec.name == name
        assert re.fullmatch(r"[0-9a-f]{64}", spec.fingerprint), name
        assert spec.documents > 0 and spec.queries > 0
        for source in spec.files:
            assert source.url.startswith("https://")
            assert re.fullmatch(r"[0-9a-f]{64}", source.sha256)
            assert source.size > 0
            filenames.add(source.filename)
            sources.add((source.url, source.sha256))
    # One local file per distinct download; qasper and qasper-qa convert the same archive.
    assert len(filenames) == len(sources)
    assert CATALOG["qasper-qa"].files == CATALOG["qasper"].files
    assert CATALOG["qasper-qa"].as_dict()["unanswerable_queries"] is True
    assert "unanswerable_queries" not in CATALOG["qasper"].as_dict()
    assert CATALOG["arguana"].ignore_identical_ids
    assert {s.split for s in CATALOG.values()} == {"test", "dev"}
    assert CATALOG["miracl-sw"].as_dict()["files"][0]["role"] == "miracl_corpus"


def test_fetch_beir_archive(tmp_path: Path) -> None:
    spec, server = _beir_spec(tmp_path, {"toy/qrels/train.tsv": QRELS, "../evil.txt": b"x"})
    root = tmp_path / "datasets"
    messages: list[str] = []
    target = fetch_dataset(spec, root, client=server.client(), log=messages.append)
    assert target == root / "toy"
    assert (target / "corpus.jsonl").read_bytes() == CORPUS
    assert (target / "qrels" / "train.tsv").is_file()
    assert not (tmp_path / "evil.txt").exists() and not (root / "evil.txt").exists()
    assert not (root / "toy.partial").exists()
    manifest = json.loads((target / MANIFEST_NAME).read_text(encoding="utf-8"))
    assert manifest["name"] == "toy" and manifest["fingerprint"] == spec.fingerprint
    assert manifest["adopted_existing_files"] is False
    status = dataset_status(spec, root)
    assert status.installed and status.managed and status.matches

    # A second fetch neither downloads nor converts again.
    again = fetch_dataset(spec, root, client=server.client(), log=messages.append)
    assert again == target and len(server.requests) == 1
    assert "already installed" in messages[-1]

    # The verified download is reused when the dataset directory is gone.
    (root / "toy" / MANIFEST_NAME).unlink()
    for file in sorted(target.rglob("*"), reverse=True):
        file.unlink() if file.is_file() else file.rmdir()
    target.rmdir()
    fetch_dataset(spec, root, client=server.client(), log=messages.append)
    assert len(server.requests) == 1
    assert any("using verified download" in m for m in messages)


def test_download_with_a_wrong_checksum_is_deleted(tmp_path: Path) -> None:
    spec, server = _beir_spec(tmp_path)
    url = spec.files[0].url
    data = bytearray(server.files[url])
    data[10] ^= 0xFF
    server.files[url] = bytes(data)
    with pytest.raises(FetchError, match="failed verification"):
        fetch_dataset(spec, tmp_path / "d", client=server.client())
    assert not list((tmp_path / "d" / ".downloads").iterdir())
    assert not (tmp_path / "d" / "toy").exists()


def test_http_errors_and_insecure_urls(tmp_path: Path) -> None:
    spec, server = _beir_spec(tmp_path)
    server.files.clear()
    with pytest.raises(FetchError, match="HTTP 404"):
        fetch_dataset(spec, tmp_path / "d", client=server.client())
    insecure = replace(spec, files=(replace(spec.files[0], url="http://example.org/toy.zip"),))
    with pytest.raises(FetchError, match="non-HTTPS"):
        fetch_dataset(insecure, tmp_path / "e", client=server.client())


def test_fingerprint_mismatch_leaves_nothing_behind(tmp_path: Path) -> None:
    spec, server = _beir_spec(tmp_path)
    wrong = replace(spec, fingerprint="0" * 64)
    with pytest.raises(FetchError, match="differs from the catalog"):
        fetch_dataset(wrong, tmp_path / "d", client=server.client())
    assert not (tmp_path / "d" / "toy").exists()
    assert not (tmp_path / "d" / "toy.partial").exists()


def test_existing_directories_are_adopted_or_refused(tmp_path: Path) -> None:
    spec, server = _beir_spec(tmp_path)
    root = tmp_path / "d"
    manual = root / "toy"
    (manual / "qrels").mkdir(parents=True)
    (manual / "corpus.jsonl").write_bytes(CORPUS)
    (manual / "queries.jsonl").write_bytes(QUERIES)
    (manual / "qrels" / "test.tsv").write_bytes(QRELS)
    fetch_dataset(spec, root, client=server.client())
    manifest = json.loads((manual / MANIFEST_NAME).read_text(encoding="utf-8"))
    assert manifest["adopted_existing_files"] is True and not server.requests

    (manual / "corpus.jsonl").write_bytes(CORPUS + b'{"_id": "d3", "text": "edit"}\n')
    with pytest.raises(FetchError, match="--force"):
        fetch_dataset(spec, root, client=server.client())
    fetch_dataset(spec, root, client=server.client(), force=True)
    assert (manual / "corpus.jsonl").read_bytes() == CORPUS
    aside = [p for p in root.iterdir() if p.name.startswith("toy.replaced-")]
    assert len(aside) == 1 and b"edit" in (aside[0] / "corpus.jsonl").read_bytes()


def test_miracl_conversion_is_deterministic(tmp_path: Path) -> None:
    corpus = gzip.compress(
        "".join(
            json.dumps({"docid": d, "title": "Ìlú", "text": t}, ensure_ascii=False) + "\n"
            for d, t in (("1#0", "Ọ̀rọ̀ àkọ́kọ́"), ("1#1", "second"))
        ).encode("utf-8")
    )
    topics = "1#0\tKí ni orúkọ ìlú náà?\n".encode()
    qrels = b"1#0\tQ0\t1#0\t1\n1#0\tQ0\t1#1\t0\n"
    files = (
        _source("https://example.org/c/docs-0.jsonl.gz", corpus, "miracl_corpus"),
        _source("https://example.org/topics.tsv", topics, "miracl_topics"),
        _source("https://example.org/qrels.tsv", qrels, "miracl_qrels"),
    )
    server = Server({f.url: d for f, d in zip(files, (corpus, topics, qrels), strict=True)})
    probe = _spec("miracl-xx", files, split="dev", fp="0" * 64)
    with pytest.raises(FetchError, match="converted fingerprint (?P<fp>[0-9a-f]{64})") as info:
        fetch_dataset(probe, tmp_path / "a", client=server.client())
    expected = re.search(r"fingerprint ([0-9a-f]{64})", str(info.value))
    assert expected is not None
    spec = replace(probe, fingerprint=expected.group(1))

    for root in (tmp_path / "b", tmp_path / "c"):
        target = fetch_dataset(spec, root, client=server.client())
        dataset = load_beir(target, "dev")
        assert [d.id for d in dataset.corpus] == ["1#0", "1#1"]
        assert dataset.corpus[0].text == "Ọ̀rọ̀ àkọ́kọ́" and dataset.corpus[0].title == "Ìlú"
        assert dataset.queries[0].text == "Kí ni orúkọ ìlú náà?"
        assert dataset.qrels == {"1#0": {"1#0": 1, "1#1": 0}}
        assert b"\r\n" not in (target / "corpus.jsonl").read_bytes()
    assert fingerprint(tmp_path / "b" / "miracl-xx", "dev") == spec.fingerprint


def test_count_mismatch_is_reported(tmp_path: Path) -> None:
    spec, server = _beir_spec(tmp_path)
    with pytest.raises(FetchError, match="catalog expects 5 and 1"):
        fetch_dataset(replace(spec, documents=5), tmp_path / "d", client=server.client())


def test_catalog_check(tmp_path: Path) -> None:
    spec = CATALOG["scifact"]
    directory = tmp_path / "scifact"
    directory.mkdir()
    assert catalog_check(directory, "test", spec.fingerprint) == {
        "name": "scifact",
        "expected_fingerprint": spec.fingerprint,
        "expected_split": "test",
        "matches": True,
    }
    assert catalog_check(directory, "test", "0" * 64)["matches"] is False  # type: ignore[index]
    assert catalog_check(tmp_path / "unknown", "test", "x") is None
    renamed = tmp_path / "mine"
    renamed.mkdir()
    (renamed / MANIFEST_NAME).write_text('{"name": "nfcorpus"}', encoding="utf-8")
    assert catalog_check(renamed, "test", "x")["name"] == "nfcorpus"  # type: ignore[index]


def test_qasper_conversion(tmp_path: Path) -> None:
    import tarfile

    from glassrag.evaluation.fetch import qasper_markdown

    paper = {
        "title": "A  Paper",
        "abstract": "We study\nthings.",
        "full_text": [
            {"section_name": "Introduction", "paragraphs": ["Intro text.", ""]},
            {"section_name": "Method ::: Data", "paragraphs": ["We used   data."]},
            {"section_name": "Method ::: Model", "paragraphs": ["A model."]},
        ],
        "qas": [
            {
                "question_id": "q1",
                "question": "What data? ",
                "answers": [
                    {"answer": {"unanswerable": False, "extractive_spans": ["data"],
                                "free_form_answer": "", "yes_no": None,
                                "evidence": ["We used data.", "FLOAT SELECTED: Table 1"]}},
                    {"answer": {"unanswerable": False, "extractive_spans": [],
                                "free_form_answer": "", "yes_no": True,
                                "evidence": ["A model."]}},
                    {"answer": {"unanswerable": True, "evidence": ["Intro text."]}},
                ],
            },
            {
                "question_id": "q2",
                "question": "Only a table?",
                "answers": [{"answer": {"unanswerable": False, "extractive_spans": ["x"],
                                        "evidence": ["FLOAT SELECTED: Figure 2"]}}],
            },
        ],
    }  # fmt: skip
    markdown = qasper_markdown(paper)
    assert markdown == (
        "## Abstract\n\nWe study things.\n\n## Introduction\n\nIntro text.\n\n"
        "## Method\n\n### Data\n\nWe used data.\n\n### Model\n\nA model.\n"
    )
    payload = json.dumps({"p1": paper}).encode()
    buffer = io.BytesIO()
    with tarfile.open(fileobj=buffer, mode="w:gz") as tar:
        info = tarfile.TarInfo("qasper-test-v0.3.json")
        info.size = len(payload)
        tar.addfile(info, io.BytesIO(payload))
        link = tarfile.TarInfo("../escape.json")
        link.type = tarfile.SYMTYPE
        link.linkname = "/etc/passwd"
        tar.addfile(link)
    archive = buffer.getvalue()
    url = "https://example.org/qasper.tgz"
    source = SourceFile(url, hashlib.sha256(archive).hexdigest(), len(archive), "qasper_tgz",
                        member="qasper-test-v0.3.json")  # fmt: skip
    probe = replace(_spec("qasper", (source,), fp="0" * 64), documents=1, queries=1)
    server = Server({url: archive})
    with pytest.raises(FetchError, match=r"converted fingerprint ([0-9a-f]{64})") as info_:
        fetch_dataset(probe, tmp_path / "a", client=server.client())
    digest = re.search(r"fingerprint ([0-9a-f]{64})", str(info_.value))
    assert digest is not None
    target = fetch_dataset(
        replace(probe, fingerprint=digest.group(1)), tmp_path / "b", client=server.client()
    )
    dataset = load_beir(target)
    assert dataset.corpus[0].format == "md" and dataset.corpus[0].title == "A Paper"
    assert [q.id for q in dataset.queries] == ["q1"]  # q2 has only figure evidence
    query = dataset.queries[0]
    assert query.evidence == (("We used data.",), ("A model.",))
    assert query.answers == ("data", "yes")
    assert dataset.qrels == {"q1": {"p1": 1}}
    assert not (tmp_path / "escape.json").exists()


def test_qasper_qa_keeps_unanswerable_questions(tmp_path: Path) -> None:
    import tarfile

    def answered(evidence: list[str]) -> dict[str, Any]:
        return {"answer": {"unanswerable": False, "extractive_spans": ["x"],
                           "evidence": evidence}}  # fmt: skip

    unanswerable = {"answer": {"unanswerable": True, "evidence": []}}
    paper = {
        "title": "P",
        "abstract": "Text.",
        "full_text": [{"section_name": "Intro", "paragraphs": ["Text."]}],
        "qas": [
            {"question_id": "q1", "question": "Answered?", "answers": [answered(["Text."])]},
            {"question_id": "q2", "question": "Nobody knows?",
             "answers": [unanswerable, unanswerable]},
            {"question_id": "q3", "question": "Mixed?",
             "answers": [unanswerable, answered(["FLOAT SELECTED: Table 1"])]},
            {"question_id": "q4", "question": "No annotation?", "answers": []},
        ],
    }  # fmt: skip
    payload = json.dumps({"p1": paper}).encode()
    buffer = io.BytesIO()
    with tarfile.open(fileobj=buffer, mode="w:gz") as tar:
        info = tarfile.TarInfo("qasper-test-v0.3.json")
        info.size = len(payload)
        tar.addfile(info, io.BytesIO(payload))
    archive = buffer.getvalue()
    url = "https://example.org/qasper.tgz"
    source = SourceFile(url, hashlib.sha256(archive).hexdigest(), len(archive), "qasper_tgz",
                        member="qasper-test-v0.3.json")  # fmt: skip
    for name, keep in (("qasper", False), ("qasper-qa", True)):
        probe = replace(
            _spec(name, (source,), fp="0" * 64),
            documents=1,
            queries=2 if keep else 1,
            unanswerable_queries=keep,
        )
        with pytest.raises(FetchError, match=r"converted fingerprint ([0-9a-f]{64})") as info_:
            fetch_dataset(probe, tmp_path / f"{name}-a", client=Server({url: archive}).client())
        digest = re.search(r"fingerprint ([0-9a-f]{64})", str(info_.value))
        assert digest is not None
        target = fetch_dataset(
            replace(probe, fingerprint=digest.group(1)),
            tmp_path / name,
            client=Server({url: archive}).client(),
        )
        dataset = load_beir(target)
        assert dataset.qrels == {"q1": {"p1": 1}}
        if not keep:
            assert [q.id for q in dataset.queries] == ["q1"]
            assert "document" not in dataset.queries[0].metadata
            continue
        assert [(q.id, q.answerable) for q in dataset.queries] == [("q1", True), ("q2", False)]
        assert all(q.metadata["document"] == "p1" for q in dataset.queries)
        assert dataset.queries[1].answers == ()


def test_hotpotqa_conversion_pools_paragraphs(tmp_path: Path) -> None:
    from glassrag.evaluation.fetch import hotpot_paragraph_id

    def question(qid: str, kind: str, context: list[list[Any]], facts: list[list[Any]]) -> dict:
        return {"_id": qid, "question": f"  {qid} question? ", "answer": "yes", "type": kind,
                "level": "hard", "context": context, "supporting_facts": facts}  # fmt: skip

    shared = ["Ed Wood", ["Edward Wood was ", "an American filmmaker."]]
    records = [
        question("q1", "comparison",
                 [["Scott Derrickson", ["Scott is American."]], shared, ["Noise", ["Other."]]],
                 [["Scott Derrickson", 0], ["Ed Wood", 1], ["Ed Wood", 0]]),
        # The same title with another text is a different paragraph.
        question("q2", "bridge", [shared, ["Noise", ["Different text."]]],
                 [["Ed Wood", 0], ["Noise", 0]]),
    ]  # fmt: skip
    payload = json.dumps(records).encode()
    url = "https://example.org/hotpot.json"
    source = _source(url, payload, "hotpotqa_json")
    probe = replace(_spec("hotpotqa", (source,), split="dev", fp="0" * 64), documents=4, queries=2)
    with pytest.raises(FetchError, match=r"converted fingerprint ([0-9a-f]{64})") as info_:
        fetch_dataset(probe, tmp_path / "a", client=Server({url: payload}).client())
    digest = re.search(r"fingerprint ([0-9a-f]{64})", str(info_.value))
    assert digest is not None
    target = fetch_dataset(
        replace(probe, fingerprint=digest.group(1)),
        tmp_path / "b",
        client=Server({url: payload}).client(),
    )
    dataset = load_beir(target, "dev")
    ed = hotpot_paragraph_id("Ed Wood", "Edward Wood was an American filmmaker.")
    scott = hotpot_paragraph_id("Scott Derrickson", "Scott is American.")
    noise2 = hotpot_paragraph_id("Noise", "Different text.")
    assert len(dataset.corpus) == 4
    assert {d.id: d.title for d in dataset.corpus}[ed] == "Ed Wood"
    assert dataset.qrels == {"q1": {ed: 1, scott: 1}, "q2": {ed: 1, noise2: 1}}
    first = dataset.queries[0]
    assert first.text == "q1 question?" and first.answers == ("yes",)
    assert first.metadata == {"type": "comparison", "level": "hard"}


def test_hotpotqa_conversion_rejects_missing_supporting_paragraphs(tmp_path: Path) -> None:
    from glassrag.evaluation.fetch import _convert_hotpotqa

    path = tmp_path / "hotpot.json"
    path.write_text(json.dumps([{"_id": "q", "question": "?", "answer": "a", "type": "bridge",
                                 "level": "hard", "context": [["A", ["x"]]],
                                 "supporting_facts": [["B", 0]]}]), encoding="utf-8")  # fmt: skip
    spec = _spec("hotpotqa", (), split="dev")
    with pytest.raises(FetchError, match="supporting paragraph"):
        _convert_hotpotqa(spec, path, tmp_path / "out")


def _musique(qid: str, paragraphs: list[tuple[str, str, bool]], **extra: Any) -> dict[str, Any]:
    record = {
        "id": qid,
        "question": f" {qid} question? ",
        "answer": "Steve Hillage",
        "answer_aliases": ["Hillage", "Steve Hillage"],
        "answerable": True,
        "question_decomposition": [],
        "paragraphs": [
            {"idx": i, "title": t, "paragraph_text": text, "is_supporting": s}
            for i, (t, text, s) in enumerate(paragraphs)
        ],
    }
    record.update(extra)
    return record


def test_musique_conversion_pools_paragraphs(tmp_path: Path) -> None:
    from glassrag.evaluation.fetch import musique_paragraph_id

    shared = ("Green", "Green is an album by Steve Hillage.", True)
    records = [
        _musique("2hop__1_2", [shared, ("Steve Hillage", "His partner is Miquette.", True),
                               ("Noise", "Other.", False)]),
        # The same title with another text is a different paragraph; three supporting.
        _musique("3hop1__1_2_3", [shared, ("Noise", "Different text.", True),
                                  ("Steve Hillage", "His partner is Miquette.", True)]),
    ]  # fmt: skip
    payload = "\n".join(json.dumps(r) for r in records).encode()
    url = "https://example.org/musique_ans_v1.0_dev.jsonl"
    source = _source(url, payload, "musique_jsonl")
    probe = replace(_spec("musique", (source,), split="dev", fp="0" * 64), documents=4, queries=2)
    with pytest.raises(FetchError, match=r"converted fingerprint ([0-9a-f]{64})") as info_:
        fetch_dataset(probe, tmp_path / "a", client=Server({url: payload}).client())
    digest = re.search(r"fingerprint ([0-9a-f]{64})", str(info_.value))
    assert digest is not None
    target = fetch_dataset(
        replace(probe, fingerprint=digest.group(1)),
        tmp_path / "b",
        client=Server({url: payload}).client(),
    )
    dataset = load_beir(target, "dev")
    green = musique_paragraph_id("Green", "Green is an album by Steve Hillage.")
    steve = musique_paragraph_id("Steve Hillage", "His partner is Miquette.")
    noise2 = musique_paragraph_id("Noise", "Different text.")
    assert len(dataset.corpus) == 4
    assert dataset.qrels == {
        "2hop__1_2": {green: 1, steve: 1},
        "3hop1__1_2_3": {green: 1, noise2: 1, steve: 1},
    }
    first, second = dataset.queries
    assert first.text == "2hop__1_2 question?"
    assert first.answers == ("Steve Hillage", "Hillage")
    assert first.metadata == {"type": "2-hop", "shape": "2hop"}
    assert second.metadata == {"type": "3-hop", "shape": "3hop1"}


@pytest.mark.parametrize(
    ("record", "message"),
    [
        (_musique("2hop__1", [("A", "x", False)]), "no supporting paragraph"),
        (_musique("2hop__1", [("A", "x", True)], answerable=False), "unanswerable"),
        (_musique("5hops__1", [("A", "x", True)]), "hop count"),
        ({"id": "2hop__1"}, "invalid record"),
    ],
)
def test_musique_conversion_rejects_bad_records(
    tmp_path: Path, record: dict[str, Any], message: str
) -> None:
    from glassrag.evaluation.fetch import _convert_musique

    path = tmp_path / "musique.jsonl"
    path.write_text(json.dumps(record) + "\n", encoding="utf-8")
    with pytest.raises(FetchError, match=message):
        _convert_musique(_spec("musique", (), split="dev"), path, tmp_path / "out")


def _2wiki(
    qid: str, kind: str, context: list[list[Any]], facts: list[list[Any]], **extra: Any
) -> dict[str, Any]:
    return {
        "_id": qid,
        "question": f"  {qid} question? ",
        "answer": " Stuart  Rosenberg ",
        "type": kind,
        "context": context,
        "supporting_facts": facts,
        **extra,
    }


def test_2wiki_conversion_pools_paragraphs(tmp_path: Path) -> None:
    from glassrag.evaluation.fetch import twowiki_paragraph_id

    # Sentences carry no leading space, unlike HotpotQA's.
    move = ["Move (1970 film)", ["Move is a comedy film.", " It was directed by Rosenberg. ", ""]]
    stuart = ["Stuart Rosenberg", ["Stuart Rosenberg was a director."]]
    records = [
        _2wiki("q1", "compositional", [move, stuart, ["Noise", ["Other."]], stuart],
               [["Move (1970 film)", 1], ["Stuart Rosenberg", 0], ["Stuart Rosenberg", 7]],
               evidences=[["Move", "director", "Stuart Rosenberg"]]),
        # Four supporting paragraphs; the same title with another text is a different paragraph.
        _2wiki("q2", "bridge_comparison", [["A", ["a"]], move, stuart, ["Noise", ["New."]]],
               [["A", 0], ["Move (1970 film)", 0], ["Stuart Rosenberg", 0], ["Noise", 0]]),
    ]  # fmt: skip
    payload = json.dumps(records).encode()
    url = "https://example.org/dev.json"
    source = _source(url, payload, "2wiki_json")
    probe = replace(_spec("2wiki", (source,), split="dev", fp="0" * 64), documents=5, queries=2)
    with pytest.raises(FetchError, match=r"converted fingerprint ([0-9a-f]{64})") as info_:
        fetch_dataset(probe, tmp_path / "a", client=Server({url: payload}).client())
    digest = re.search(r"fingerprint ([0-9a-f]{64})", str(info_.value))
    assert digest is not None
    target = fetch_dataset(
        replace(probe, fingerprint=digest.group(1)),
        tmp_path / "b",
        client=Server({url: payload}).client(),
    )
    dataset = load_beir(target, "dev")
    move_text = "Move is a comedy film. It was directed by Rosenberg."
    move_id = twowiki_paragraph_id("Move (1970 film)", move_text)
    stuart_id = twowiki_paragraph_id("Stuart Rosenberg", "Stuart Rosenberg was a director.")
    corpus = {d.id: d for d in dataset.corpus}
    assert len(corpus) == 5
    assert (corpus[move_id].title, corpus[move_id].text) == ("Move (1970 film)", move_text)
    assert dataset.qrels == {
        "q1": {move_id: 1, stuart_id: 1},
        "q2": {
            move_id: 1,
            stuart_id: 1,
            twowiki_paragraph_id("A", "a"): 1,
            twowiki_paragraph_id("Noise", "New."): 1,
        },
    }
    first, second = dataset.queries
    assert first.text == "q1 question?" and first.answers == ("Stuart Rosenberg",)
    assert first.metadata == {"type": "compositional"}
    assert second.metadata == {"type": "bridge_comparison"}


@pytest.mark.parametrize(
    ("payload", "message"),
    [
        ([_2wiki("q", "comparison", [["A", ["x"]]], [["B", 0]])], "supporting paragraph"),
        ([_2wiki("q", "comparison", [["A", ["x"]]], [])], "supporting paragraph"),
        ([_2wiki("q", "4-hop", [["A", ["x"]]], [["A", 0]])], "unknown question type"),
        ([{"_id": "q"}], "invalid record"),
        ({"data": []}, "expected a list"),
    ],
)
def test_2wiki_conversion_rejects_bad_records(tmp_path: Path, payload: Any, message: str) -> None:
    from glassrag.evaluation.fetch import _convert_2wiki

    path = tmp_path / "dev.json"
    path.write_text(json.dumps(payload), encoding="utf-8")
    with pytest.raises(FetchError, match=message):
        _convert_2wiki(_spec("2wiki", (), split="dev"), path, tmp_path / "out")
