"""Evaluation sets: questions with judged documents, parsed from JSONL or CSV uploads.

Relevance is judged per document by ``source_key``. Document IDs derive from the collection and
the source key, so a judgment survives re-ingestion. Parsing collects every problem with its line
number so a file can be fixed in one pass.
"""

from __future__ import annotations

import csv
import io
import json
from collections.abc import Iterable, Mapping
from typing import Any

from pydantic import BaseModel, ConfigDict, Field

from rag_engine.core.errors import EvalSetRejectedError

MAX_ID_LENGTH = 128
MAX_QUESTION_LENGTH = 4000
FIELDS = ("id", "question", "relevant", "answers", "answerable")
_JSONL_TYPES = {"application/jsonl", "application/x-ndjson", "application/x-jsonlines"}
_CSV_TYPES = {"text/csv", "application/csv"}
_RELEVANT_SHAPE = (
    "relevant must be a list of source keys or an object mapping source keys to grades"
)

Problems = list[dict[str, Any]]


class EvalItem(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    id: str
    question: str
    relevant: dict[str, int] = Field(default_factory=dict)
    answers: list[str] = Field(default_factory=list)
    answerable: bool = True


def _problem(line: int | None, message: str) -> dict[str, Any]:
    return {"line": line, "message": message}


def _format(filename: str | None, content_type: str | None) -> str | None:
    name = (filename or "").lower()
    if name.endswith((".jsonl", ".ndjson")):
        return "jsonl"
    if name.endswith(".csv"):
        return "csv"
    kind = (content_type or "").split(";")[0].strip().lower()
    if kind in _JSONL_TYPES:
        return "jsonl"
    if kind in _CSV_TYPES:
        return "csv"
    return None


def _jsonl_rows(text: str, problems: Problems) -> list[tuple[int, dict[str, Any]]]:
    rows: list[tuple[int, dict[str, Any]]] = []
    for number, line in enumerate(text.splitlines(), start=1):
        if not line.strip():
            continue
        try:
            value = json.loads(line)
        except json.JSONDecodeError as exc:
            problems.append(_problem(number, f"invalid JSON: {exc.msg}"))
            continue
        if not isinstance(value, dict):
            problems.append(_problem(number, "each line must be a JSON object"))
            continue
        rows.append((number, value))
    return rows


def _csv_relevant(text: str) -> dict[str, object]:
    result: dict[str, object] = {}
    for raw in text.split(";"):
        part = raw.strip()
        if not part:
            continue
        key, separator, grade = part.rpartition(":")
        if separator and key.strip() and grade.strip().isdigit():
            result[key.strip()] = int(grade)
        else:
            result[part] = 1
    return result


def _csv_rows(text: str, problems: Problems) -> list[tuple[int, dict[str, Any]]]:
    reader = csv.DictReader(io.StringIO(text, newline=""))
    header = reader.fieldnames or []
    if "question" not in header:
        problems.append(_problem(1, "the header must include a question column"))
        return []
    unknown = [column for column in header if column not in FIELDS]
    if unknown:
        problems.extend(_problem(1, f"unknown column '{column}'") for column in unknown)
        return []
    rows: list[tuple[int, dict[str, Any]]] = []
    for record in reader:
        line = reader.line_num
        if None in record:
            problems.append(_problem(line, "the row has more values than the header"))
            continue
        values = {key: (value or "").strip() for key, value in record.items()}
        if not any(values.values()):
            continue
        raw: dict[str, Any] = {"question": values.get("question", "")}
        if values.get("id"):
            raw["id"] = values["id"]
        if values.get("relevant"):
            raw["relevant"] = _csv_relevant(values["relevant"])
        if values.get("answers"):
            raw["answers"] = [a.strip() for a in values["answers"].split("|") if a.strip()]
        if values.get("answerable"):
            flag = values["answerable"].lower()
            raw["answerable"] = {"true": True, "false": False}.get(flag, values["answerable"])
        rows.append((line, raw))
    return rows


def _relevant(value: Any, line: int, problems: Problems) -> dict[str, int] | None:
    if isinstance(value, list):
        if not all(isinstance(key, str) and key.strip() for key in value):
            problems.append(_problem(line, _RELEVANT_SHAPE))
            return None
        return {key.strip(): 1 for key in value}
    if isinstance(value, dict):
        result: dict[str, int] = {}
        for key, grade in value.items():
            if not str(key).strip():
                problems.append(_problem(line, _RELEVANT_SHAPE))
                return None
            if isinstance(grade, bool) or not isinstance(grade, int) or grade < 1:
                problems.append(
                    _problem(line, f"grade for '{key}' must be an integer of at least 1")
                )
                return None
            result[str(key).strip()] = grade
        return result
    problems.append(_problem(line, _RELEVANT_SHAPE))
    return None


def _item(raw: Mapping[str, Any], line: int, index: int, problems: Problems) -> EvalItem | None:
    before = len(problems)
    problems.extend(_problem(line, f"unknown field '{key}'") for key in raw if key not in FIELDS)
    item_id = raw.get("id", f"q{index + 1}")
    if not isinstance(item_id, str) or not item_id.strip() or len(item_id) > MAX_ID_LENGTH:
        problems.append(
            _problem(line, f"id must be a non-empty string of at most {MAX_ID_LENGTH} characters")
        )
    question = raw.get("question")
    if not isinstance(question, str) or not question.strip():
        problems.append(_problem(line, "question is required"))
    elif len(question) > MAX_QUESTION_LENGTH:
        problems.append(_problem(line, f"question is longer than {MAX_QUESTION_LENGTH} characters"))
    relevant = _relevant(raw.get("relevant", []), line, problems)
    answers = raw.get("answers", [])
    if not isinstance(answers, list) or not all(isinstance(a, str) for a in answers):
        problems.append(_problem(line, "answers must be a list of strings"))
    answerable = raw.get("answerable", True)
    if not isinstance(answerable, bool):
        problems.append(_problem(line, "answerable must be true or false"))
    elif relevant is not None:
        if answerable and not relevant:
            problems.append(
                _problem(line, "an answerable question needs at least one relevant document")
            )
        if not answerable and relevant:
            problems.append(
                _problem(line, "an unanswerable question cannot have relevant documents")
            )
    if len(problems) > before or relevant is None:
        return None
    return EvalItem(
        id=str(item_id).strip(),
        question=str(question).strip(),
        relevant=relevant,
        answers=[a.strip() for a in answers if a.strip()],
        answerable=bool(answerable),
    )


def _reject(problems: Problems) -> EvalSetRejectedError:
    # File-level problems first, then by line; the sort is stable within a line.
    ordered = sorted(problems, key=lambda p: -1 if p["line"] is None else p["line"])
    return EvalSetRejectedError(ordered)


def parse_eval_set(
    data: bytes, filename: str | None, content_type: str | None, *, max_items: int
) -> list[EvalItem]:
    """Parse and validate an upload, or raise ``EvalSetRejectedError`` listing every problem."""
    kind = _format(filename, content_type)
    if kind is None:
        raise _reject([_problem(None, "upload a .jsonl or .csv file")])
    try:
        text = data.decode("utf-8-sig")
    except UnicodeDecodeError:
        raise _reject([_problem(None, "the file is not valid UTF-8")]) from None
    problems: Problems = []
    rows = _jsonl_rows(text, problems) if kind == "jsonl" else _csv_rows(text, problems)
    items: list[EvalItem] = []
    seen: set[str] = set()
    for index, (line, raw) in enumerate(rows):
        item = _item(raw, line, index, problems)
        if item is None:
            continue
        if item.id in seen:
            problems.append(_problem(line, f"duplicate id '{item.id}'"))
            continue
        seen.add(item.id)
        items.append(item)
    if not rows and not problems:
        problems.append(_problem(None, "the set has no questions"))
    if len(rows) > max_items:
        problems.append(
            _problem(None, f"the set has {len(rows)} questions; the limit is {max_items}")
        )
    if problems:
        raise _reject(problems)
    return items


def relevant_keys(items: Iterable[EvalItem]) -> dict[str, list[str]]:
    """Map each judged source key to the IDs of the items that cite it."""
    keys: dict[str, list[str]] = {}
    for item in items:
        for key in item.relevant:
            keys.setdefault(key, []).append(item.id)
    return dict(sorted(keys.items()))
