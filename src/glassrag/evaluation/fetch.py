"""Download, verify and convert catalog datasets into the BEIR layout.

Every downloaded file is checked against the catalog's size and SHA-256 before it is used, and the
converted dataset against the catalog fingerprint, so a dataset directory either holds exactly the
catalogued bytes or the fetch fails. Conversion is deterministic: the same downloads give the same
files on every machine.

Archives are read member by member (only the expected names are copied, never ``extractall``),
with a size cap, so a crafted archive cannot write outside the target directory.
"""

from __future__ import annotations

import gzip
import hashlib
import json
import re
import shutil
import tarfile
import zipfile
from collections.abc import Callable, Iterator, Mapping
from dataclasses import dataclass
from datetime import UTC, datetime
from importlib import metadata as importlib_metadata
from pathlib import Path
from typing import IO, Any

import httpx

from glassrag.core.errors import InvalidInputError
from glassrag.evaluation.catalog import MANIFEST_NAME, DatasetSpec, SourceFile, read_manifest
from glassrag.evaluation.datasets import fingerprint, load_beir

DOWNLOADS_DIR = ".downloads"
MAX_MEMBER_BYTES = 2 * 1024**3
_CHUNK = 1 << 20

Log = Callable[[str], None]


class FetchError(InvalidInputError):
    """A download or conversion failed verification."""


@dataclass(frozen=True)
class DatasetStatus:
    name: str
    path: Path
    installed: bool
    managed: bool
    fingerprint: str | None
    matches: bool


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for block in iter(lambda: handle.read(_CHUNK), b""):
            digest.update(block)
    return digest.hexdigest()


def _verified(path: Path, source: SourceFile) -> bool:
    return path.is_file() and path.stat().st_size == source.size and _sha256(path) == source.sha256


def _client() -> httpx.Client:
    try:
        version = importlib_metadata.version("glassrag")
    except importlib_metadata.PackageNotFoundError:  # pragma: no cover - source checkout
        version = "dev"
    return httpx.Client(
        follow_redirects=True,
        timeout=httpx.Timeout(60.0, connect=20.0),
        headers={"User-Agent": f"glassrag/{version} (benchmark dataset fetch)"},
    )


def download(
    source: SourceFile, directory: Path, client: httpx.Client, log: Log = lambda _m: None
) -> Path:
    """Download one file into ``directory`` (reusing a verified copy) and verify it."""
    directory.mkdir(parents=True, exist_ok=True)
    target = directory / source.filename
    if _verified(target, source):
        log(f"using verified download {source.filename}")
        return target
    if not source.url.startswith("https://"):
        raise FetchError(f"refusing a non-HTTPS download: {source.url}")
    partial = target.with_name(target.name + ".part")
    log(f"downloading {source.url} ({source.size / 1024**2:.1f} MB)")
    digest = hashlib.sha256()
    written = 0
    try:
        with client.stream("GET", source.url) as response, partial.open("wb") as handle:
            if response.status_code != 200:
                raise FetchError(f"download failed with HTTP {response.status_code}: {source.url}")
            for block in response.iter_bytes(_CHUNK):
                written += len(block)
                if written > source.size:
                    raise FetchError(f"{source.filename} is larger than expected ({source.size} B)")
                digest.update(block)
                handle.write(block)
    except httpx.HTTPError as exc:
        partial.unlink(missing_ok=True)
        raise FetchError(f"download failed: {source.url}: {exc}") from exc
    except BaseException:
        partial.unlink(missing_ok=True)
        raise
    if written != source.size or digest.hexdigest() != source.sha256:
        partial.unlink(missing_ok=True)
        raise FetchError(
            f"{source.filename} failed verification: got {written} B, sha256 "
            f"{digest.hexdigest()}; expected {source.size} B, sha256 {source.sha256}"
        )
    partial.replace(target)
    return target


def _copy_limited(reader: IO[bytes], writer: IO[bytes], name: str) -> None:
    copied = 0
    for block in iter(lambda: reader.read(_CHUNK), b""):
        copied += len(block)
        if copied > MAX_MEMBER_BYTES:
            raise FetchError(f"archive member {name} exceeds {MAX_MEMBER_BYTES} bytes")
        writer.write(block)


def _convert_beir(spec: DatasetSpec, archive: Path, target: Path) -> None:
    prefix = f"{spec.name}/"
    qrels_name = re.compile(rf"^{re.escape(prefix)}qrels/([A-Za-z0-9_-]+)\.tsv$")
    wanted: dict[str, Path] = {}
    with zipfile.ZipFile(archive) as zf:
        for name in zf.namelist():
            if name in (f"{prefix}corpus.jsonl", f"{prefix}queries.jsonl"):
                wanted[name] = target / name[len(prefix) :]
            elif match := qrels_name.match(name):
                wanted[name] = target / "qrels" / f"{match.group(1)}.tsv"
        if f"{prefix}corpus.jsonl" not in wanted or f"{prefix}queries.jsonl" not in wanted:
            raise FetchError(f"{archive.name} does not contain {prefix}corpus.jsonl/queries.jsonl")
        for name, destination in sorted(wanted.items()):
            destination.parent.mkdir(parents=True, exist_ok=True)
            with zf.open(name) as reader, destination.open("wb") as writer:
                _copy_limited(reader, writer, name)


def _lines(path: Path, *, compressed: bool = False) -> Iterator[str]:
    opener: Any = gzip.open if compressed else open
    with opener(path, "rt", encoding="utf-8", newline="") as handle:
        for raw in handle:
            line = raw.rstrip("\r\n")
            if line.strip():
                yield line


def _write_jsonl(path: Path, records: Iterator[dict[str, Any]]) -> None:
    with path.open("w", encoding="utf-8", newline="\n") as handle:
        for record in records:
            handle.write(json.dumps(record, ensure_ascii=False) + "\n")


def _convert_miracl(spec: DatasetSpec, files: Mapping[str, Path], target: Path) -> None:
    def corpus() -> Iterator[dict[str, Any]]:
        for number, line in enumerate(_lines(files["miracl_corpus"], compressed=True), start=1):
            try:
                record = json.loads(line)
                yield {
                    "_id": str(record["docid"]),
                    "title": str(record.get("title") or ""),
                    "text": str(record.get("text") or ""),
                }
            except (ValueError, KeyError) as exc:
                raise FetchError(f"corpus line {number}: invalid record") from exc

    def queries() -> Iterator[dict[str, Any]]:
        for number, line in enumerate(_lines(files["miracl_topics"]), start=1):
            qid, sep, text = line.partition("\t")
            if not sep or not qid:
                raise FetchError(f"topics line {number}: expected 'id<TAB>text'")
            yield {"_id": qid, "text": text}

    target.mkdir(parents=True, exist_ok=True)
    _write_jsonl(target / "corpus.jsonl", corpus())
    _write_jsonl(target / "queries.jsonl", queries())
    (target / "qrels").mkdir(exist_ok=True)
    with (target / "qrels" / f"{spec.split}.tsv").open("w", encoding="utf-8", newline="\n") as out:
        out.write("query-id\tcorpus-id\tscore\n")
        for number, line in enumerate(_lines(files["miracl_qrels"]), start=1):
            parts = line.split()
            if len(parts) != 4:
                raise FetchError(f"qrels line {number}: expected 'qid Q0 docid grade'")
            qid, _, docid, grade = parts
            try:
                int(grade)
            except ValueError as exc:
                raise FetchError(f"qrels line {number}: grade is not an integer") from exc
            out.write(f"{qid}\t{docid}\t{grade}\n")


def _one_line(text: object) -> str:
    return " ".join(str(text).split())


def qasper_markdown(paper: dict[str, Any]) -> str:
    """A Qasper paper as Markdown: the abstract, then sections (``A ::: B`` nests ``B`` in ``A``).

    Each paragraph is written on one line so that its text survives parsing unchanged.
    """
    parts = ["## Abstract", "", _one_line(paper.get("abstract") or ""), ""]
    previous: list[str] = []
    for section in paper.get("full_text") or []:
        name = str(section.get("section_name") or "")
        path = [p.strip() for p in name.split(":::") if p.strip()]
        common = 0
        while common < min(len(path), len(previous)) and path[common] == previous[common]:
            common += 1
        for depth in range(common, len(path)):
            parts += [f"{'#' * min(6, depth + 2)} {path[depth]}", ""]
        previous = path
        for paragraph in section.get("paragraphs") or []:
            text = _one_line(paragraph)
            if text:
                parts += [text, ""]
    return "\n".join(parts).strip() + "\n"


def _qasper_answers(answer: dict[str, Any]) -> list[str]:
    if answer.get("extractive_spans"):
        return [_one_line(s) for s in answer["extractive_spans"] if _one_line(s)]
    if answer.get("free_form_answer"):
        return [_one_line(answer["free_form_answer"])]
    if answer.get("yes_no") is not None:
        return ["yes" if answer["yes_no"] else "no"]
    return []


def _qasper_query(qa: dict[str, Any], paper_id: str) -> dict[str, Any] | None:
    """A query record with each annotator's text evidence; ``None`` without any."""
    evidence: list[list[str]] = []
    answers: list[str] = []
    for entry in qa.get("answers") or []:
        answer = entry.get("answer") or {}
        if answer.get("unanswerable"):
            continue
        passages = [
            _one_line(e)
            for e in answer.get("evidence") or []
            if _one_line(e) and not str(e).startswith("FLOAT SELECTED")
        ]
        if passages:
            evidence.append(passages)
        answers += [a for a in _qasper_answers(answer) if a not in answers]
    if not evidence:
        return None
    return {
        "_id": str(qa["question_id"]),
        "text": _one_line(qa["question"]),
        "answers": answers,
        "evidence": evidence,
        "metadata": {"paper": paper_id},
    }


def _qasper_unanswerable(qa: dict[str, Any], paper_id: str) -> dict[str, Any] | None:
    """A query record for a question every annotator marked unanswerable; ``None`` otherwise."""
    entries = [entry.get("answer") or {} for entry in qa.get("answers") or []]
    if not entries or not all(answer.get("unanswerable") for answer in entries):
        return None
    return {
        "_id": str(qa["question_id"]),
        "text": _one_line(qa["question"]),
        "answers": [],
        "answerable": False,
        "metadata": {"paper": paper_id, "document": paper_id},
    }


def _convert_qasper(spec: DatasetSpec, archive: Path, target: Path) -> None:
    member = spec.files[0].member
    if member is None:
        raise FetchError("the Qasper source names no archive member")
    with tarfile.open(archive, "r:gz") as tar:
        try:
            info = tar.getmember(member)
        except KeyError as exc:
            raise FetchError(f"{archive.name} has no member {member}") from exc
        if not info.isfile() or info.size > MAX_MEMBER_BYTES:
            raise FetchError(f"{member} is not a regular file of acceptable size")
        handle = tar.extractfile(info)
        if handle is None:
            raise FetchError(f"cannot read {member}")
        with handle:
            papers: dict[str, Any] = json.load(handle)

    queries: list[dict[str, Any]] = []
    for paper_id, paper in papers.items():
        for qa in paper.get("qas") or []:
            query = _qasper_query(qa, paper_id)
            if query is None and spec.unanswerable_queries:
                query = _qasper_unanswerable(qa, paper_id)
            if query is not None:
                if spec.unanswerable_queries:
                    query["metadata"]["document"] = paper_id
                queries.append(query)
    target.mkdir(parents=True, exist_ok=True)
    _write_jsonl(
        target / "corpus.jsonl",
        (
            {
                "_id": paper_id,
                "title": _one_line(paper.get("title") or ""),
                "text": qasper_markdown(paper),
                "format": "md",
            }
            for paper_id, paper in papers.items()
        ),
    )
    _write_jsonl(target / "queries.jsonl", iter(queries))
    (target / "qrels").mkdir(exist_ok=True)
    with (target / "qrels" / f"{spec.split}.tsv").open("w", encoding="utf-8", newline="\n") as out:
        out.write("query-id\tcorpus-id\tscore\n")
        for query in queries:
            if query.get("answerable", True):
                out.write(f"{query['_id']}\t{query['metadata']['paper']}\t1\n")


def hotpot_paragraph_id(title: str, text: str) -> str:
    """Corpus ID of a HotpotQA paragraph: a few titles occur with two different texts."""
    digest = hashlib.sha256(f"{title}\n{text}".encode()).hexdigest()
    return f"hp-{digest[:16]}"


def _question_list(path: Path) -> list[Any]:
    try:
        records = json.loads(path.read_text(encoding="utf-8"))
    except ValueError as exc:
        raise FetchError(f"{path.name} is not valid JSON") from exc
    if not isinstance(records, list):
        raise FetchError(f"{path.name}: expected a list of questions")
    return records


def _convert_hotpotqa(spec: DatasetSpec, path: Path, target: Path) -> None:
    """Pool every question's context paragraphs into one corpus; supporting ones are judged."""
    records = _question_list(path)
    corpus: dict[str, dict[str, Any]] = {}
    queries: list[dict[str, Any]] = []
    qrels: list[tuple[str, str]] = []
    for number, record in enumerate(records, start=1):
        try:
            qid = str(record["_id"])
            paragraphs: dict[str, str] = {}
            for title, sentences in record["context"]:
                text = "".join(str(s) for s in sentences).strip()
                doc_id = hotpot_paragraph_id(str(title), text)
                corpus.setdefault(doc_id, {"_id": doc_id, "title": str(title), "text": text})
                paragraphs.setdefault(str(title), doc_id)
            supporting = sorted({str(title) for title, _ in record["supporting_facts"]})
            missing = [title for title in supporting if title not in paragraphs]
            if missing or not supporting:
                raise FetchError(f"question {number}: supporting paragraph not in its context")
            queries.append(
                {
                    "_id": qid,
                    "text": _one_line(record["question"]),
                    "answers": [_one_line(record["answer"])],
                    "metadata": {"type": str(record["type"]), "level": str(record["level"])},
                }
            )
            qrels.extend((qid, paragraphs[title]) for title in supporting)
        except (KeyError, TypeError, ValueError) as exc:
            raise FetchError(f"question {number}: invalid record") from exc
    _write_pooled(spec, target, corpus, queries, qrels)


def _write_pooled(
    spec: DatasetSpec,
    target: Path,
    corpus: dict[str, dict[str, Any]],
    queries: list[dict[str, Any]],
    qrels: list[tuple[str, str]],
) -> None:
    """Write a pooled multi-hop dataset (one corpus for all questions) in the BEIR layout."""
    target.mkdir(parents=True, exist_ok=True)
    _write_jsonl(target / "corpus.jsonl", iter(corpus.values()))
    _write_jsonl(target / "queries.jsonl", iter(queries))
    (target / "qrels").mkdir(exist_ok=True)
    with (target / "qrels" / f"{spec.split}.tsv").open("w", encoding="utf-8", newline="\n") as out:
        out.write("query-id\tcorpus-id\tscore\n")
        for qid, doc_id in qrels:
            out.write(f"{qid}\t{doc_id}\t1\n")


def musique_paragraph_id(title: str, text: str) -> str:
    """Corpus ID of a MuSiQue paragraph: titles repeat with different texts."""
    digest = hashlib.sha256(f"{title}\n{text}".encode()).hexdigest()
    return f"mq-{digest[:16]}"


_MUSIQUE_SHAPE = re.compile(r"([234])hop\d*")


def _convert_musique(spec: DatasetSpec, path: Path, target: Path) -> None:
    """Pool every question's paragraphs into one corpus; supporting ones are judged."""
    corpus: dict[str, dict[str, Any]] = {}
    queries: list[dict[str, Any]] = []
    qrels: list[tuple[str, str]] = []
    with path.open(encoding="utf-8") as lines:
        for number, line in enumerate(lines, start=1):
            if not line.strip():
                continue
            try:
                record = json.loads(line)
                qid = str(record["id"])
                shape = qid.split("__", maxsplit=1)[0]
                hops = _MUSIQUE_SHAPE.fullmatch(shape)
                if hops is None:
                    raise FetchError(f"question {number}: unknown hop count in {qid!r}")
                if not record["answerable"]:
                    raise FetchError(f"question {number}: unanswerable question in MuSiQue-Ans")
                supporting: list[str] = []
                for paragraph in record["paragraphs"]:
                    title = str(paragraph["title"])
                    text = str(paragraph["paragraph_text"]).strip()
                    doc_id = musique_paragraph_id(title, text)
                    corpus.setdefault(doc_id, {"_id": doc_id, "title": title, "text": text})
                    if paragraph["is_supporting"] and doc_id not in supporting:
                        supporting.append(doc_id)
                if not supporting:
                    raise FetchError(f"question {number}: no supporting paragraph")
                answers = [_one_line(record["answer"])]
                for alias in record.get("answer_aliases") or []:
                    if _one_line(alias) and _one_line(alias) not in answers:
                        answers.append(_one_line(alias))
                queries.append(
                    {
                        "_id": qid,
                        "text": _one_line(record["question"]),
                        "answers": answers,
                        "metadata": {"type": f"{hops.group(1)}-hop", "shape": shape},
                    }
                )
                qrels.extend((qid, doc_id) for doc_id in supporting)
            except (KeyError, TypeError, ValueError, AttributeError) as exc:
                raise FetchError(f"question {number}: invalid record") from exc
    _write_pooled(spec, target, corpus, queries, qrels)


def twowiki_paragraph_id(title: str, text: str) -> str:
    """Corpus ID of a 2WikiMultihopQA paragraph."""
    digest = hashlib.sha256(f"{title}\n{text}".encode()).hexdigest()
    return f"2w-{digest[:16]}"


_2WIKI_TYPES = frozenset({"bridge_comparison", "comparison", "compositional", "inference"})


def _convert_2wiki(spec: DatasetSpec, path: Path, target: Path) -> None:
    """Pool every question's context paragraphs into one corpus; supporting ones are judged.

    The file has HotpotQA's format, except that its sentences carry no leading space (so they are
    joined with one) and its questions no difficulty level.
    """
    corpus: dict[str, dict[str, Any]] = {}
    queries: list[dict[str, Any]] = []
    qrels: list[tuple[str, str]] = []
    for number, record in enumerate(_question_list(path), start=1):
        try:
            qid = str(record["_id"])
            kind = str(record["type"])
            if kind not in _2WIKI_TYPES:
                raise FetchError(f"question {number}: unknown question type {kind!r}")
            paragraphs: dict[str, str] = {}
            for title, sentences in record["context"]:
                text = " ".join(filter(None, (str(s).strip() for s in sentences)))
                doc_id = twowiki_paragraph_id(str(title), text)
                corpus.setdefault(doc_id, {"_id": doc_id, "title": str(title), "text": text})
                paragraphs.setdefault(str(title), doc_id)
            supporting = sorted({str(title) for title, _ in record["supporting_facts"]})
            if not supporting or any(title not in paragraphs for title in supporting):
                raise FetchError(f"question {number}: supporting paragraph not in its context")
            queries.append(
                {
                    "_id": qid,
                    "text": _one_line(record["question"]),
                    "answers": [_one_line(record["answer"])],
                    "metadata": {"type": kind},
                }
            )
            qrels.extend((qid, paragraphs[title]) for title in supporting)
        except (KeyError, TypeError, ValueError) as exc:
            raise FetchError(f"question {number}: invalid record") from exc
    _write_pooled(spec, target, corpus, queries, qrels)


def convert(spec: DatasetSpec, downloads: Mapping[str, Path], target: Path) -> None:
    """Write ``spec``'s dataset in the BEIR layout into ``target`` (an empty directory)."""
    target.mkdir(parents=True, exist_ok=True)
    if "beir_zip" in downloads:
        _convert_beir(spec, downloads["beir_zip"], target)
    elif "qasper_tgz" in downloads:
        _convert_qasper(spec, downloads["qasper_tgz"], target)
    elif "hotpotqa_json" in downloads:
        _convert_hotpotqa(spec, downloads["hotpotqa_json"], target)
    elif "musique_jsonl" in downloads:
        _convert_musique(spec, downloads["musique_jsonl"], target)
    elif "2wiki_json" in downloads:
        _convert_2wiki(spec, downloads["2wiki_json"], target)
    else:
        _convert_miracl(spec, downloads, target)


def _write_manifest(
    spec: DatasetSpec, target: Path, digest: str, *, adopted: bool, downloads: list[SourceFile]
) -> None:
    manifest = {
        "name": spec.name,
        "fingerprint": digest,
        "fetched_at": datetime.now(UTC).isoformat(timespec="seconds"),
        "adopted_existing_files": adopted,
        "downloads": [{"file": f.filename, "sha256": f.sha256} for f in downloads],
        "catalog": spec.as_dict(),
    }
    (target / MANIFEST_NAME).write_text(
        json.dumps(manifest, indent=2, ensure_ascii=False) + "\n", encoding="utf-8", newline="\n"
    )


def _check_counts(spec: DatasetSpec, directory: Path) -> None:
    dataset = load_beir(directory, spec.split)
    if (len(dataset.corpus), len(dataset.queries)) != (spec.documents, spec.queries):
        raise FetchError(
            f"{spec.name}: converted dataset has {len(dataset.corpus)} documents and "
            f"{len(dataset.queries)} queries; the catalog expects {spec.documents} and "
            f"{spec.queries}"
        )


def _try_fingerprint(directory: Path, split: str) -> str | None:
    try:
        return fingerprint(directory, split)
    except InvalidInputError:
        return None


def dataset_status(spec: DatasetSpec, root: Path) -> DatasetStatus:
    directory = root / spec.name
    digest = _try_fingerprint(directory, spec.split) if directory.is_dir() else None
    return DatasetStatus(
        name=spec.name,
        path=directory,
        installed=digest is not None,
        managed=read_manifest(directory) is not None,
        fingerprint=digest,
        matches=digest == spec.fingerprint,
    )


def fetch_dataset(
    spec: DatasetSpec,
    root: Path,
    *,
    client: httpx.Client | None = None,
    force: bool = False,
    log: Log = lambda _m: None,
) -> Path:
    """Install ``spec`` under ``root / spec.name`` and return that directory.

    An installed copy that matches the catalog is kept. An existing directory without a manifest
    is adopted when its fingerprint matches; otherwise it is refused unless ``force``, in which
    case it is moved aside (never deleted) before the fresh copy is written.
    """
    target = root / spec.name
    if target.exists():
        status = dataset_status(spec, root)
        if status.matches and not force:
            if not status.managed:
                _write_manifest(spec, target, spec.fingerprint, adopted=True, downloads=[])
                log(f"{spec.name}: existing files match the catalog; adopted")
            else:
                log(f"{spec.name}: already installed and verified")
            return target
        if not force:
            raise FetchError(
                f"{target} exists and does not match the catalog fingerprint; "
                "rerun with --force to move it aside and fetch a fresh copy"
            )
        aside = target.with_name(f"{spec.name}.replaced-{datetime.now(UTC):%Y%m%dT%H%M%SZ}")
        target.rename(aside)
        log(f"{spec.name}: moved the existing directory to {aside.name}")

    own_client = client is None
    http = client or _client()
    try:
        downloads: dict[str, Path] = {
            source.role: download(source, root / DOWNLOADS_DIR, http, log) for source in spec.files
        }
    finally:
        if own_client:
            http.close()

    partial = target.with_name(f"{spec.name}.partial")
    if partial.exists():
        shutil.rmtree(partial)
    try:
        log(f"{spec.name}: converting")
        convert(spec, downloads, partial)
        digest = fingerprint(partial, spec.split)
        if digest != spec.fingerprint:
            raise FetchError(
                f"{spec.name}: converted fingerprint {digest} differs from the catalog's "
                f"{spec.fingerprint}"
            )
        _check_counts(spec, partial)
        _write_manifest(spec, partial, digest, adopted=False, downloads=list(spec.files))
    except BaseException:
        shutil.rmtree(partial, ignore_errors=True)
        raise
    partial.rename(target)
    log(f"{spec.name}: installed in {target}")
    return target
