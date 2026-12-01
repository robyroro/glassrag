"""Parsing and validating evaluation sets."""

from __future__ import annotations

import time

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
            "grade for 'a.md' must be an integer from 1 to 10",
        ),
        (
            '{"question": "q", "relevant": {"a.md": true}}',
            "grade for 'a.md' must be an integer from 1 to 10",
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
        {"line": None, "message": "the set has more than 2 questions; the limit is 2"}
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
        {"line": 2, "message": "grade for 'a.md' must be an integer from 1 to 10"}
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


CLOSING = "only the first 100 problems are listed; fix them and upload again"
OK_LINE = '{"question": "x", "relevant": ["a.md"]}'


def test_problem_list_is_bounded() -> None:
    details = problems("\n".join("{}" for _ in range(300)))
    assert details is not None and len(details) == 101
    assert details[-1] == {"line": None, "message": CLOSING}
    assert all(p["line"] is not None for p in details[:-1])


def test_rows_are_counted_only_up_to_the_limit() -> None:
    five = "\n".join(OK_LINE for _ in range(5))
    assert problems(five, max_items=2) == [
        {"line": None, "message": "the set has more than 2 questions; the limit is 2"}
    ]
    assert len(parse(five, max_items=5)) == 5


def test_jsonl_splits_on_newlines_only() -> None:
    items = parse('{"question": "a\u2028b\u2029c\u0085d", "relevant": ["a.md"]}\r\n' + OK_LINE)
    assert [item.question for item in items] == ["a\u2028b\u2029c\u0085d", "x"]


def test_csv_grade_suffixes() -> None:
    windows_key = "C:" + chr(92) + "docs" + chr(92) + "a.md"
    items = parse(f"question,relevant\nx,a.md:²;{windows_key};b.md:3\n", "set.csv")
    assert items[0].relevant == {"a.md:²": 1, windows_key: 1, "b.md": 3}
    grade = "must be an integer from 1 to 10"
    for suffix in ("-1", "2.5", "+2", "11", "0"):
        assert problems(f"question,relevant\nx,b.md:{suffix}\n", "set.csv") == [
            {"line": 2, "message": f"grade for 'b.md' {grade}"}
        ]


def test_grade_upper_bound() -> None:
    assert parse('{"question": "q", "relevant": {"a.md": 10}}')[0].relevant == {"a.md": 10}
    assert problems('{"question": "q", "relevant": {"a.md": 11}}') == [
        {"line": 1, "message": "grade for 'a.md' must be an integer from 1 to 10"}
    ]


def test_csv_reports_the_first_line_of_a_record() -> None:
    text = 'question,relevant\n"line one\nline two\nline three",a.md:0\nok,a.md\n'
    assert problems(text, "set.csv") == [
        {"line": 2, "message": "grade for 'a.md' must be an integer from 1 to 10"}
    ]
    later = 'question,relevant\nok,a.md\n\n"two\nlines",a.md:0\n'
    assert problems(later, "set.csv") == [
        {"line": 4, "message": "grade for 'a.md' must be an integer from 1 to 10"}
    ]


def test_csv_header_handling() -> None:
    items = parse(" Question , RELEVANT\nx, a.md\n", "set.csv")
    assert items[0].relevant == {"a.md": 1}
    assert problems("question,question\nx,y\n", "set.csv") == [
        {"line": 1, "message": "column 'question' appears twice"}
    ]
    assert problems("question;relevant\nx;a.md\n", "set.csv") == [
        {
            "line": 1,
            "message": "the header must include a question column; separate columns with commas",
        }
    ]
    assert problems("", "set.csv") == [{"line": None, "message": "the file is empty"}]
    assert problems("\n \n", "set.csv") == [{"line": None, "message": "the file is empty"}]
    assert problems("question,relevant\n", "set.csv") == [
        {"line": None, "message": "the set has no questions"}
    ]


def test_csv_oversized_field_is_a_problem() -> None:
    details = problems("question\n" + "x" * 200_000 + "\n", "set.csv")
    assert details is not None and details[0]["line"] == 2
    assert str(details[0]["message"]).startswith("invalid CSV")


def test_duplicate_source_keys() -> None:
    message = "source key 'a.md' is listed twice"
    assert problems('{"question": "q", "relevant": ["a.md", " a.md"]}') == [
        {"line": 1, "message": message}
    ]
    assert problems('{"question": "q", "relevant": {"a.md": 1, " a.md": 2}}') == [
        {"line": 1, "message": message}
    ]
    assert problems("question,relevant\nx,a.md;a.md:2\n", "set.csv") == [
        {"line": 2, "message": message}
    ]


def test_lengths_are_checked_after_stripping() -> None:
    padded = " " + "x" * 128 + " "
    assert parse(f'{{"id": "{padded}", "question": "q", "relevant": ["a.md"]}}')[0].id == "x" * 128
    assert problems('{"id": "' + "x" * 129 + '", "question": "q", "relevant": ["a.md"]}') == [
        {"line": 1, "message": "id must be a non-empty string of at most 128 characters"}
    ]
    assert problems('{"id": "  ", "question": "q", "relevant": ["a.md"]}') == [
        {"line": 1, "message": "id must be a non-empty string of at most 128 characters"}
    ]
    long_question = " " + "x" * 4000 + " "
    assert len(parse(f'{{"question": "{long_question}", "relevant": ["a.md"]}}')) == 1


def test_default_id_collision_is_explained() -> None:
    assert problems(
        '{"id": "q2", "question": "x", "relevant": ["a.md"]}\n'
        '{"question": "y", "relevant": ["a.md"]}'
    ) == [
        {
            "line": 2,
            "message": "duplicate id 'q2' (the default id for this row); give the row an id",
        }
    ]


def test_accepted_edge_cases() -> None:
    assert parse('{"question": "q", "answerable": false, "relevant": []}')[0].answerable is False
    assert len(parse(OK_LINE + "\n" + OK_LINE, max_items=2)) == 2
    item = parse('{"question": "q", "relevant": ["a.md"], "answers": ["  a ", " ", "b"]}')[0]
    assert item.answers == ["a", "b"]
    csv_items = parse("question,relevant,answerable\nx,a.md,TRUE\ny,,False\n", "set.csv")
    assert [i.answerable for i in csv_items] == [True, False]


def test_bom_and_crlf() -> None:
    jsonl = "\ufeff" + OK_LINE + "\r\n" + OK_LINE.replace('"x"', '"y"') + "\r\n"
    assert [i.question for i in parse(jsonl)] == ["x", "y"]
    csv_text = "\ufeffquestion,relevant\r\nx,a.md\r\ny,b.md:2\r\n"
    items = parse(csv_text, "set.csv")
    assert [i.relevant for i in items] == [{"a.md": 1}, {"b.md": 2}]


def test_closing_line_is_added_whenever_the_cap_is_reached() -> None:
    details = problems("\n".join("not json" for _ in range(150)))
    assert details is not None and len(details) == 101
    assert details[-1] == {"line": None, "message": CLOSING}
    # Exactly 100 problems from 50 rows, then valid rows: the cap is reached, so the line is true.
    details = problems("\n".join(["{}"] * 50 + [OK_LINE] * 5))
    assert details is not None and details[-1]["message"] == CLOSING
    # Fewer than 100 problems never get the closing line.
    few = problems("\n".join(["{}"] * 10))
    assert few is not None and len(few) == 20 and all(p["line"] is not None for p in few)


def test_validation_is_linear_in_the_input_size() -> None:
    keys = ", ".join(f'"k{i}.md"' for i in range(50_000))
    started = time.perf_counter()
    items = parse('{"question": "q", "relevant": [' + keys + "]}")
    assert len(items[0].relevant) == 50_000
    header = ",".join(["question"] * 40_000)
    assert problems(header + "\nx\n", "set.csv") == [
        {"line": 1, "message": "column 'question' appears twice"}
    ]
    assert time.perf_counter() - started < 2


def test_csv_unterminated_quote_is_a_problem() -> None:
    details = problems('question,relevant\nok,a.md\n"never closed\n', "set.csv")
    assert details is not None and len(details) == 1
    assert details[0]["line"] == 3
    assert str(details[0]["message"]).startswith("invalid CSV:")


@pytest.mark.parametrize(
    "line",
    [
        r'{"question": "bad \ud800 text", "relevant": ["a.md"]}',
        r'{"question": "q", "relevant": ["bad\udc00.md"]}',
        r'{"question": "q", "relevant": {"bad\udc00.md": 1}}',
        r'{"id": "x\ud800", "question": "q", "relevant": ["a.md"]}',
        r'{"question": "q", "answers": ["a\ud800"], "relevant": ["a.md"]}',
    ],
)
def test_lone_surrogate_escapes_are_rejected(line: str) -> None:
    assert problems(line) == [
        {"line": 1, "message": "text contains invalid Unicode (a lone surrogate escape)"}
    ]


def test_invalid_unicode_is_reported_once_per_row() -> None:
    line = r'{"question": "a\ud800", "answers": ["b\ud800"], "relevant": ["c\ud800"]}'
    assert problems(line) == [
        {"line": 1, "message": "text contains invalid Unicode (a lone surrogate escape)"}
    ]
    valid = r'{"question": "café 😀", "relevant": ["a.md"]}'  # a surrogate pair
    assert parse(valid)[0].question == "café \U0001f600"
