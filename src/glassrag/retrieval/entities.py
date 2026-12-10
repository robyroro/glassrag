"""Rule-based entity keys for graph expansion: what a chunk is about and which names it mentions.

No model is involved. A chunk is *about* its document's title. It *mentions* the proper-noun
phrases in its text: maximal runs of capitalized words, which may contain a few lowercase
connectors ("Bank of the West", "Ludwig van Beethoven"). Every shorter span of a run that is some
chunk's *about* key counts too, so "Academy Award winner Tom Hanks" mentions "tom hanks" when a
page about Tom Hanks exists.

The rules rely on capitalization: they work for English and other Latin-script languages, and
find no mentions in scripts without case (CJK, Arabic, ...), whose chunks keep their *about* keys.
"""

from __future__ import annotations

import re
import unicodedata
from collections.abc import Container

MAX_RUN_WORDS = 8
MAX_SPAN_WORDS = 6

CONNECTORS = frozenset("of the de da di del der van von la le du al bin ibn".split())

# Capitalized words that are not names on their own: sentence openers, pronouns, months, days.
COMMON_WORDS = frozenset(
    (
        "a about above according across after afterwards again against all also although among "
        "an and another any as at because before behind being below beside besides between both "
        "but by despite during each early either even every except few following for former "
        "from further furthermore he her here hers herself him himself his how however i if in "
        "including inside instead into it its itself later latter like many meanwhile more "
        "moreover most much my neither no nor not now of off often on once one only or other "
        "others our out outside over per perhaps prior rather several she since so some soon "
        "still such than that the their theirs them themselves then there thereafter therefore "
        "these they this those though through throughout thus to today together toward towards "
        "two under unlike until up upon us very via was we what whatever when whenever where "
        "whereas whether which while who whom whose why with within without yet you your "
        "january february march april may june july august september october november december "
        "monday tuesday wednesday thursday friday saturday sunday"
    ).split()
)

_TOKEN_RE = re.compile(r"[^\W\d_](?:[\w'’\-]*\w)?|\d[\w.,]*|[^\w\s]")
_SENTENCE_END = frozenset(".!?")
_PARENTHETICAL_RE = re.compile(r"\s*\([^)]*\)\s*$")
_EDGE_PUNCTUATION = " \t\n.,;:!?\"'`“”‘’"


def normalize_key(text: str) -> str | None:
    """The comparable form of a name, or ``None`` if nothing name-like is left."""
    key = unicodedata.normalize("NFKC", text).replace("’", "'").casefold()
    key = " ".join(key.split()).strip(_EDGE_PUNCTUATION)
    if key.startswith("the "):
        key = key[4:]
    if key.endswith("'s"):
        key = key[:-2]
    key = key.strip(_EDGE_PUNCTUATION)
    # Initials ("J.", "Jay - Z") and numbers are not names.
    if sum(char.isalpha() for char in key) < 2 or key in COMMON_WORDS:
        return None
    return key


def about_keys(title: str) -> frozenset[str]:
    """Keys of a document title: the title, without a trailing "(...)", and before a comma."""
    forms = {title, _PARENTHETICAL_RE.sub("", title)}
    forms.update(form.split(",", 1)[0] for form in list(forms) if "," in form)
    return frozenset(key for form in forms if (key := normalize_key(form)) is not None)


def _normal_text(text: str) -> str:
    """``text`` in the normal form of entity keys (NFKC, casefolded, collapsed whitespace)."""
    return " ".join(unicodedata.normalize("NFKC", text).replace("’", "'").casefold().split())


def named_by(question: str, title: str) -> bool:
    """Whether one of ``title``'s about keys occurs in ``question`` as a whole phrase.

    Phrase matching, not the question's extracted names: the extractor drops initials ("J. M.
    Barrie" gives "barrie") and splits "Monsters vs. Aliens".
    """
    text = _normal_text(question)
    return any(
        re.search(r"(?<![^\W_])" + re.escape(key) + r"(?![^\W_])", text) is not None
        for key in about_keys(title)
    )


def _runs(text: str) -> list[list[str]]:
    """Maximal runs of capitalized words, with inner connectors kept."""
    runs: list[list[str]] = []
    run: list[str] = []
    sentence_start = True

    def flush() -> None:
        while run and run[-1] in CONNECTORS:
            run.pop()
        if run:
            runs.append(list(run))
        run.clear()

    for match in _TOKEN_RE.finditer(text):
        token = match.group()
        if token[0].isalpha():
            if token[0].isupper():
                if not run and sentence_start and token.casefold() in COMMON_WORDS:
                    pass  # "The", "In", "However" opening a sentence
                else:
                    run.append(token)
            elif run and token in CONNECTORS:
                run.append(token)
            else:
                flush()
            sentence_start = False
        else:
            flush()
            sentence_start = token in _SENTENCE_END
    flush()
    return runs


def mention_candidates(text: str) -> tuple[frozenset[str], frozenset[str]]:
    """Keys of the runs in ``text``, and keys of their shorter spans.

    A run always counts as a mention; a span counts only while it is some chunk's *about* key, so
    ``mention_keys(text, known) == runs | (spans & known)``. Keeping the spans lets the entity
    graph add or drop those mentions when a page about the name is added or deleted.
    """
    runs: set[str] = set()
    spans: set[str] = set()
    for words in _runs(text):
        if len(words) <= MAX_RUN_WORDS and (key := normalize_key(" ".join(words))) is not None:
            runs.add(key)
        if len(words) == 1:
            continue
        for start in range(len(words)):
            if words[start] in CONNECTORS:
                continue
            for end in range(start + 1, min(start + MAX_SPAN_WORDS, len(words)) + 1):
                if end - start == len(words) or words[end - 1] in CONNECTORS:
                    continue
                key = normalize_key(" ".join(words[start:end]))
                if key is not None:
                    spans.add(key)
    return frozenset(runs), frozenset(spans)


def mention_keys(text: str, known: Container[str] = frozenset()) -> frozenset[str]:
    """Keys of the names in ``text``: each run, and each shorter span of it that is ``known``."""
    runs, spans = mention_candidates(text)
    return runs | {key for key in spans if key in known}
