from __future__ import annotations

import pytest

from rag_engine.retrieval.entities import about_keys, mention_keys, normalize_key


@pytest.mark.parametrize(
    ("text", "key"),
    [
        ("Steve Hillage", "steve hillage"),
        ("  The   Beatles ", "beatles"),
        ("Tom Hanks's", "tom hanks"),
        ("Tom Hanks’s", "tom hanks"),
        ("Ford's Theatre", "ford's theatre"),
        ("“Green”.", "green"),
        ("1987", None),
        ("J.", None),
        ("The", None),
        ("January", None),
        ("", None),
    ],
)
def test_normalize_key(text: str, key: str | None) -> None:
    assert normalize_key(text) == key


def test_about_keys_strip_parentheticals_and_qualifiers() -> None:
    assert about_keys("Green (Steve Hillage album)") == {"green (steve hillage album)", "green"}
    assert about_keys("Springfield, Illinois") == {"springfield, illinois", "springfield"}
    assert about_keys("The Beatles") == {"beatles"}
    assert about_keys("1999") == frozenset()


def test_mentions_are_runs_of_capitalized_words() -> None:
    text = (
        "Green is the fourth album by English guitarist Steve Hillage, recorded with "
        "Miquette Giraudy for Virgin Records in 1978."
    )
    assert mention_keys(text) == {
        "green",
        "english",
        "steve hillage",
        "miquette giraudy",
        "virgin records",
    }


def test_connectors_join_names_but_do_not_end_them() -> None:
    text = "He worked for the Bank of the West and studied Ludwig van Beethoven of Bonn."
    keys = mention_keys(text)
    assert "bank of the west" in keys
    assert "ludwig van beethoven of bonn" in keys
    assert not any(key.endswith((" of", " the")) for key in keys)


def test_sentence_openers_and_pronouns_are_dropped() -> None:
    text = "The album sold well. In Paris it charted. However, Paris loved it. He said I agreed."
    assert mention_keys(text) == {"paris"}


def test_known_titles_are_found_inside_longer_runs() -> None:
    text = "Academy Award Winner Tom Hanks starred. American Jazz Guitarist Grant Green played."
    known = {"tom hanks", "grant green", "award"}
    keys = mention_keys(text, known)
    assert {"tom hanks", "grant green", "award"} <= keys
    assert "academy award winner tom hanks" in keys
    # Spans that are not titles are not added.
    assert "academy award" not in keys
    assert "winner tom" not in keys


def test_long_runs_only_contribute_known_spans() -> None:
    text = "One Two Three Four Five Six Seven Eight Nine Ten Eleven wrote."
    assert mention_keys(text) == frozenset()
    assert mention_keys(text, {"four five"}) == {"four five"}


def test_numbers_and_uncased_scripts_give_no_mentions() -> None:
    assert mention_keys("In 1998, 42 people came.") == frozenset()
    assert mention_keys("東京は日本の首都です。") == frozenset()


def test_named_by_matches_title_keys_as_whole_phrases() -> None:
    from rag_engine.retrieval.entities import named_by

    question = "Which playwright lived a longer life, Edward Albee or J. M. Barrie?"
    assert named_by(question, "J. M. Barrie")  # initials the name extractor drops
    assert named_by(
        "Did Lewis Allen or Danny DeVito play Louie De Palma?", "Lewis Allen (director)"
    )
    assert named_by("Was Keri Hulme’s novel first?", "Keri Hulme")  # curly apostrophe
    assert named_by("My Dog Tulip or Monsters vs. Aliens?", "Monsters vs. Aliens")
    assert not named_by(question, "Reed A. Albee")
    assert not named_by("Born in Germany?", "Germ")  # whole words only
    assert not named_by("Which one?", "")  # no key, never named
