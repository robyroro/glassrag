"""Parsing and validating evaluation sets."""

from __future__ import annotations

import pytest

from rag_engine.core.errors import EvalSetRejectedError
from rag_engine.evaluation.sets import EvalItem, parse_eval_set, relevant_keys


def parse(text: str, filename: str = "set.jsonl", max_items: int = 1000) -> list[EvalItem]:
    return parse_eval_set(text.encode("utf-8"), filename, None, max_items=max_items)


def problems(
    text: str, filename: str = "set.jsonl", max_items: int = 1000
) -> list[dict[str, object]] | None:
    with pytest.raises(EvalSetRejectedError) as info:
        parse(text, filename, max_items)
    return info.value.details


def test_jsonl_items_with_defaults() -> None:
    items = parse(
        '{"question": "What is ECONNRESET?", "relevant": ["errors.md"]}\n'
        "\n"
        '{"id": "t", "question": "Timeouts?", "relevant": {"timeouts.md": 2, "errors.md": 1},'
        ' "answers": ["did not answer"]}\n'
        '{"question": "Office wifi?", "answerable": false}\n'
    )
    assert [item.id for item in items] == ["q1", "t", "q3"]
    assert items[0].relevant == {"errors.md": 1} and items[0].answerable
    assert items[1].relevant == {"timeouts.md": 2, "errors.md": 1}
    assert items[1].answers == ["did not answer"]
    assert items[2].relevant == {} and not items[2].answerable


def test_csv_items() -> None:
    items = parse(
        "id,question,relevant,answers,answerable\n"
        "r,What is ECONNRESET?,errors.md:2;timeouts.md,reset|RST,\n"
        ",Office wifi?,,,false\n",
        "set.csv",
    )
    assert items[0] == EvalItem(
        id="r",
        question="What is ECONNRESET?",
        relevant={"errors.md": 2, "timeouts.md": 1},
        answers=["reset", "RST"],
        answerable=True,
    )
    assert items[1].id == "q2" and items[1].answerable is False and items[1].relevant == {}


@pytest.mark.parametrize(
    ("line", "message"),
    [
        ('{"relevant": ["a.md"]}', "question is required"),
        (
            '{"question": "' + "x" * 4001 + '", "relevant": ["a.md"]}',
            "question is longer than 4000 characters",
        ),
        (
            '{"id": 7, "question": "q", "relevant": ["a.md"]}',
            "id must be a non-empty string of at most 128 characters",
        ),
        (
            '{"question": "q", "relevant": "a.md"}',
            "relevant must be a list of source keys or an object mapping source keys to grades",
        ),
        (
            '{"question": "q", "relevant": {"a.md": 0}}',
            "grade for 'a.md' must be an integer of at least 1",
        ),
        (
            '{"question": "q", "relevant": {"a.md": true}}',
            "grade for 'a.md' must be an integer of at least 1",
        ),
        ('{"question": "q"}', "an answerable question needs at least one relevant document"),
        (
            '{"question": "q", "relevant": ["a.md"], "answerable": false}',
            "an unanswerable question cannot have relevant documents",
        ),
        (
            '{"question": "q", "relevant": ["a.md"], "answers": "x"}',
            "answers must be a list of strings",
        ),
        (
            '{"question": "q", "relevant": ["a.md"], "answerable": "yes"}',
            "answerable must be true or false",
        ),
        ('{"question": "q", "relevant": ["a.md"], "grade": 1}', "unknown field 'grade'"),
        ("[1, 2]", "each line must be a JSON object"),
        ("{not json", "invalid JSON: Expecting property name enclosed in double quotes"),
    ],
)
def test_jsonl_problems(line: str, message: str) -> None:
    assert problems(line) == [{"line": 1, "message": message}]


def test_every_problem_is_reported_in_line_order() -> None:
    details = problems('{"question": ""}\n{"question": "ok", "relevant": ["a.md"]}\nnot json\n')
    assert details == [
        {"line": 1, "message": "question is required"},
        {"line": 1, "message": "an answerable question needs at least one relevant document"},
        {"line": 3, "message": "invalid JSON: Expecting value"},
    ]


def test_duplicate_ids_and_limits() -> None:
    assert problems(
        '{"id": "a", "question": "x", "relevant": ["a.md"]}\n'
        '{"id": "a", "question": "y", "relevant": ["a.md"]}'
    ) == [{"line": 2, "message": "duplicate id 'a'"}]
    three = "\n".join('{"question": "x", "relevant": ["a.md"]}' for _ in range(3))
    assert problems(three, max_items=2) == [
        {"line": None, "message": "the set has 3 questions; the limit is 2"}
    ]
    assert problems("\n\n") == [{"line": None, "message": "the set has no questions"}]


def test_file_level_problems() -> None:
    with pytest.raises(EvalSetRejectedError) as info:
        parse_eval_set(b"\xff\xfe", "set.jsonl", None, max_items=10)
    assert info.value.details == [{"line": None, "message": "the file is not valid UTF-8"}]
    assert problems("x", "set.txt") == [{"line": None, "message": "upload a .jsonl or .csv file"}]
    by_type = parse_eval_set(
        b'{"question": "x", "relevant": ["a.md"]}', None, "application/x-ndjson", max_items=10
    )
    assert by_type[0].question == "x"


def test_csv_problems() -> None:
    assert problems("id,text\n1,x\n", "set.csv") == [
        {"line": 1, "message": "the header must include a question column"}
    ]
    assert problems("question,grade\nx,1\n", "set.csv") == [
        {"line": 1, "message": "unknown column 'grade'"}
    ]
    assert problems("question,relevant\nx,a.md,extra\n", "set.csv") == [
        {"line": 2, "message": "the row has more values than the header"}
    ]
    assert problems("question,relevant\nx,a.md:0\n", "set.csv") == [
        {"line": 2, "message": "grade for 'a.md' must be an integer of at least 1"}
    ]
    assert problems("question,relevant,answerable\nx,a.md,maybe\n", "set.csv") == [
        {"line": 2, "message": "answerable must be true or false"}
    ]


def test_relevant_keys_lists_items_per_document() -> None:
    items = parse(
        '{"id": "a", "question": "x", "relevant": ["e.md", "t.md"]}\n'
        '{"id": "b", "question": "y", "relevant": ["e.md"]}'
    )
    assert relevant_keys(items) == {"e.md": ["a", "b"], "t.md": ["a"]}
