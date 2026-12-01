"""Evaluation sets: questions with judged documents, parsed from JSONL or CSV uploads.

Relevance is judged per document by ``source_key``. Document IDs derive from the collection and
the source key, so a judgment survives re-ingestion. Parsing collects problems with their line
numbers so a file can be fixed in few passes; the work and the list are bounded.
"""

from __future__ import annotations

import csv
import io
import json
import re
from collections import Counter
from collections.abc import Iterable, Mapping
from typing import Any

from pydantic import BaseModel, ConfigDict, Field

from rag_engine.core.errors import EvalSetRejectedError

MAX_ID_LENGTH = 128
MAX_QUESTION_LENGTH = 4000
MAX_GRADE = 10
MAX_PROBLEMS = 100
FIELDS = ("id", "question", "relevant", "answers", "answerable")
_JSONL_TYPES = {"application/jsonl", "application/x-ndjson", "application/x-jsonlines"}
_CSV_TYPES = {"text/csv", "application/csv"}
_RELEVANT_SHAPE = (
    "relevant must be a list of source keys or an object mapping source keys to grades"
)
_ID_SHAPE = f"id must be a non-empty string of at most {MAX_ID_LENGTH} characters"
_GRADE_DIGITS = re.compile(r"[0-9]+")
_GRADE_LOOKALIKE = re.compile(r"[+-]?\d+(\.\d*)?")


class EvalItem(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    id: str
    question: str
    relevant: dict[str, int] = Field(default_factory=dict)
    answers: list[str] = Field(default_factory=list)
    answerable: bool = True


class Problems:
    """Collects problems, keeping at most ``MAX_PROBLEMS`` of them."""

    def __init__(self) -> None:
        self.items: list[dict[str, Any]] = []
        self.attempts = 0

    @property
    def full(self) -> bool:
        return len(self.items) >= MAX_PROBLEMS

    def add(self, line: int | None, message: str) -> None:
        self.attempts += 1
        if self.full:
            return
        self.items.append({"line": line, "message": message})

    def __bool__(self) -> bool:
        return bool(self.items)


Rows = list[tuple[int, dict[str, Any]]]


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


def _jsonl_rows(text: str, problems: Problems, max_items: int) -> Rows:
    rows: Rows = []
    # Only "\n" separates records: JSON strings may hold U+2028, U+2029 or U+0085 unescaped.
    for number, line in enumerate(text.split("\n"), start=1):
        if problems.full or len(rows) > max_items:
            break
        if not line.strip():
            continue
        try:
            value = json.loads(line)
        except json.JSONDecodeError as exc:
            problems.add(number, f"invalid JSON: {exc.msg}")
            continue
        if not isinstance(value, dict):
            problems.add(number, "each line must be a JSON object")
            continue
        rows.append((number, value))
    return rows


def _csv_relevant(text: str, line: int, problems: Problems) -> dict[str, object]:
    result: dict[str, object] = {}
    for raw in text.split(";"):
        part = raw.strip()
        if not part:
            continue
        key, separator, suffix = part.rpartition(":")
        key, suffix = key.strip(), suffix.strip()
        grade: object = 1
        if separator and key and _GRADE_DIGITS.fullmatch(suffix):
            grade = int(suffix) if len(suffix) <= 18 else suffix
        elif separator and key and _GRADE_LOOKALIKE.fullmatch(suffix):
            grade = suffix  # looks like a number but is not a valid grade; reported later
        else:
            key = part
        if key in result:
            problems.add(line, f"source key '{key}' is listed twice")
            continue
        result[key] = grade
    return result


def _csv_rows(text: str, problems: Problems, max_items: int) -> Rows:
    if not text.strip():
        problems.add(None, "the file is empty")
        return []
    reader = csv.reader(io.StringIO(text, newline=""), skipinitialspace=True, strict=True)
    rows: Rows = []
    previous = 0
    try:
        header = [cell.strip().lower() for cell in next(reader)]
        previous = reader.line_num
        if "question" not in header:
            hint = "; separate columns with commas" if len(header) == 1 and ";" in header[0] else ""
            problems.add(1, f"the header must include a question column{hint}")
            return []
        duplicates = sorted(c for c, n in Counter(header).items() if n > 1)
        unknown = [column for column in header if column not in FIELDS]
        for column in duplicates:
            problems.add(1, f"column '{column}' appears twice")
        for column in unknown:
            problems.add(1, f"unknown column '{column}'")
        if duplicates or unknown:
            return []
        for record in reader:
            line = previous + 1  # where the record starts; line_num is where it ends
            previous = reader.line_num
            if problems.full or len(rows) > max_items:
                break
            if len(record) > len(header):
                problems.add(line, "the row has more values than the header")
                continue
            values = {name: cell.strip() for name, cell in zip(header, record, strict=False)}
            if not any(values.values()):
                continue
            raw: dict[str, Any] = {"question": values.get("question", "")}
            if values.get("id"):
                raw["id"] = values["id"]
            if values.get("relevant"):
                # A duplicate-key problem lands before _item's snapshot; any problem rejects the
                # whole set, so _item accepting this row is harmless.
                raw["relevant"] = _csv_relevant(values["relevant"], line, problems)
            if values.get("answers"):
                raw["answers"] = [a.strip() for a in values["answers"].split("|") if a.strip()]
            if values.get("answerable"):
                flag = values["answerable"].lower()
                raw["answerable"] = {"true": True, "false": False}.get(flag, values["answerable"])
            rows.append((line, raw))
    except csv.Error as exc:
        problems.add(previous + 1, f"invalid CSV: {exc}")
    return rows


def _relevant_list(value: list[Any], line: int, problems: Problems) -> dict[str, int] | None:
    if not all(isinstance(key, str) and key.strip() for key in value):
        problems.add(line, _RELEVANT_SHAPE)
        return None
    keys = [key.strip() for key in value]
    repeated = next((key for key, n in Counter(keys).items() if n > 1), None)
    if repeated is not None:
        problems.add(line, f"source key '{repeated}' is listed twice")
        return None
    return dict.fromkeys(keys, 1)


def _relevant_object(value: dict[Any, Any], line: int, problems: Problems) -> dict[str, int] | None:
    result: dict[str, int] = {}
    for raw_key, grade in value.items():
        key = str(raw_key).strip()
        if not key:
            problems.add(line, _RELEVANT_SHAPE)
            return None
        if key in result:
            problems.add(line, f"source key '{key}' is listed twice")
            return None
        if isinstance(grade, bool) or not isinstance(grade, int) or not 1 <= grade <= MAX_GRADE:
            problems.add(line, f"grade for '{key}' must be an integer from 1 to {MAX_GRADE}")
            return None
        result[key] = grade
    return result


def _relevant(value: Any, line: int, problems: Problems) -> dict[str, int] | None:
    if isinstance(value, list):
        return _relevant_list(value, line, problems)
    if isinstance(value, dict):
        return _relevant_object(value, line, problems)
    problems.add(line, _RELEVANT_SHAPE)
    return None


def _has_invalid_unicode(raw: Mapping[str, Any]) -> bool:
    """True if any text of the row cannot be encoded as UTF-8 (a lone surrogate escape)."""
    relevant = raw.get("relevant")
    answers = raw.get("answers")
    texts: list[Any] = [raw.get("id"), raw.get("question")]
    if isinstance(answers, list):
        texts.extend(answers)
    if isinstance(relevant, (list, dict)):
        texts.extend(relevant)  # list items, or the keys of an object
    for text in texts:
        if isinstance(text, str):
            try:
                text.encode("utf-8")
            except UnicodeEncodeError:
                return True
    return False


def _item(raw: Mapping[str, Any], line: int, index: int, problems: Problems) -> EvalItem | None:
    before = problems.attempts
    for key in raw:
        if key not in FIELDS:
            problems.add(line, f"unknown field '{key}'")
    item_id = raw.get("id", f"q{index + 1}")
    if not isinstance(item_id, str) or not 0 < len(item_id.strip()) <= MAX_ID_LENGTH:
        problems.add(line, _ID_SHAPE)
    question = raw.get("question")
    if not isinstance(question, str) or not question.strip():
        problems.add(line, "question is required")
    elif len(question.strip()) > MAX_QUESTION_LENGTH:
        problems.add(line, f"question is longer than {MAX_QUESTION_LENGTH} characters")
    relevant = _relevant(raw.get("relevant", []), line, problems)
    answers = raw.get("answers", [])
    if not isinstance(answers, list) or not all(isinstance(a, str) for a in answers):
        problems.add(line, "answers must be a list of strings")
    if _has_invalid_unicode(raw):
        problems.add(line, "text contains invalid Unicode (a lone surrogate escape)")
    answerable = raw.get("answerable", True)
    if not isinstance(answerable, bool):
        problems.add(line, "answerable must be true or false")
    elif relevant is not None:
        if answerable and not relevant:
            problems.add(line, "an answerable question needs at least one relevant document")
        if not answerable and relevant:
            problems.add(line, "an unanswerable question cannot have relevant documents")
    if problems.attempts > before or relevant is None:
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
    ordered = sorted(problems.items, key=lambda p: -1 if p["line"] is None else p["line"])
    if len(problems.items) >= MAX_PROBLEMS:
        ordered.append(
            {
                "line": None,
                "message": f"only the first {MAX_PROBLEMS} problems are listed; "
                "fix them and upload again",
            }
        )
    return EvalSetRejectedError(ordered)


def _file_problem(message: str) -> EvalSetRejectedError:
    problems = Problems()
    problems.add(None, message)
    return _reject(problems)


def parse_eval_set(
    data: bytes, filename: str | None, content_type: str | None, *, max_items: int
) -> list[EvalItem]:
    """Parse and validate an upload, or raise ``EvalSetRejectedError`` listing the problems.

    At most ``MAX_PROBLEMS`` problems are listed and at most ``max_items + 1`` rows are read, so
    a hostile or broken file costs bounded work.
    """
    kind = _format(filename, content_type)
    if kind is None:
        raise _file_problem("upload a .jsonl or .csv file")
    try:
        text = data.decode("utf-8-sig")
    except UnicodeDecodeError:
        raise _file_problem("the file is not valid UTF-8") from None
    problems = Problems()
    if kind == "jsonl":
        rows = _jsonl_rows(text, problems, max_items)
    else:
        rows = _csv_rows(text, problems, max_items)
    items: list[EvalItem] = []
    seen: set[str] = set()
    for index, (line, raw) in enumerate(rows):
        if problems.full:
            break
        item = _item(raw, line, index, problems)
        if item is None:
            continue
        if item.id in seen:
            hint = " (the default id for this row); give the row an id" if "id" not in raw else ""
            problems.add(line, f"duplicate id '{item.id}'{hint}")
            continue
        seen.add(item.id)
        items.append(item)
    if not rows and not problems:
        problems.add(None, "the set has no questions")
    if len(rows) > max_items:
        problems.add(None, f"the set has more than {max_items} questions; the limit is {max_items}")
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
