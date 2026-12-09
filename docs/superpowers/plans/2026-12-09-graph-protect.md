# Graph expansion: keep named pages — Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** `retrieval.graph.protect_named`: a placed graph chunk never pushes a hit about an entity the
question names out of `top_k` (spec `docs/superpowers/specs/2026-12-09-graph-protect-design.md`).

**Architecture:** `entities.named_by(question, title)` decides "named"; `GraphExpander._place` takes an
optional `named` predicate and keeps named candidates while filling `top_k` in today's order; the
expander passes the predicate when the setting is on and reports `named`/`unplaced` in the trace.

**Tech Stack:** Python 3.12, pydantic settings, pytest. Checks: `.venv/Scripts/ruff check src tests
scripts examples`, `.venv/Scripts/ruff format --check src tests scripts examples`, `.venv/Scripts/mypy src`,
`.venv/Scripts/python.exe -m pytest -q`.

---

### Task 1: `named_by`

**Files:** Modify `src/rag_engine/retrieval/entities.py`; Test `tests/unit/test_entities.py` (append).

- [ ] **Step 1: Failing test**

```python
def test_named_by_matches_title_keys_as_whole_phrases() -> None:
    from rag_engine.retrieval.entities import named_by

    question = "Which playwright lived a longer life, Edward Albee or J. M. Barrie?"
    assert named_by(question, "J. M. Barrie")  # initials the name extractor drops
    assert named_by("Did Lewis Allen or Danny DeVito play Louie De Palma?", "Lewis Allen (director)")
    assert named_by("Was Keri Hulme’s novel first?", "Keri Hulme")  # possessive, curly apostrophe
    assert named_by("My Dog Tulip or Monsters vs. Aliens?", "Monsters vs. Aliens")
    assert not named_by(question, "Reed A. Albee")
    assert not named_by("Born in Germany?", "Germ")  # whole words only
    assert not named_by("Which one?", "")  # no key, never named
```

- [ ] **Step 2:** `pytest tests/unit/test_entities.py -k named_by` → FAIL (ImportError).
- [ ] **Step 3: Implement** (below `about_keys`):

```python
def _normal_text(text: str) -> str:
    """Text in the normal form of entity keys, for phrase matching."""
    return " ".join(unicodedata.normalize("NFKC", text).replace("’", "'").casefold().split())


def named_by(question: str, title: str) -> bool:
    """Whether one of ``title``'s about keys occurs in ``question`` as a whole phrase."""
    text = _normal_text(question)
    return any(
        re.search(r"(?<![^\W_])" + re.escape(key) + r"(?![^\W_])", text) is not None
        for key in about_keys(title)
    )
```

- [ ] **Step 4:** the test passes. **Step 5:** commit "Add named_by: whether a question names a title".

### Task 2: setting, placement and trace

**Files:** Modify `src/rag_engine/config.py` (`GraphSettings`), `src/rag_engine/retrieval/graph.py`
(module docstring item 4, `_place`, `expand`); Test `tests/unit/test_graph.py`.

- [ ] **Step 1: Failing tests**

```python
def test_protected_placement_keeps_named_hits() -> None:
    from rag_engine.retrieval.graph import _Neighbour

    hits = _hits("abcde")
    one = [(_Neighbour("x", 1.0, 0.0, 1.0), _hits("x")[0])]
    place = GraphExpander._place
    # Today x takes rank 5 and pushes e out; a named e stays and x is not placed.
    assert [h.chunk.id for h in place(hits, one, 5, first_rank=6)] == list("abcdx")
    named_e = lambda hit: hit.chunk.id == "e"  # noqa: E731
    assert [h.chunk.id for h in place(hits, one, 5, first_rank=6, named=named_e)] == list("abcde")
    # With room after first_rank the lowest unnamed hit gives way instead.
    assert [h.chunk.id for h in place(hits, one, 5, first_rank=3, named=named_e)] == list("abxce")
    # A named placed chunk is kept like a named hit; hits beyond top_k are never pulled up.
    named_x = lambda hit: hit.chunk.id in "xf"  # noqa: E731
    long = _hits("abcdef")
    assert [h.chunk.id for h in place(long, one, 5, first_rank=6, named=named_x)] == list("abcdx")


def test_protect_named_keeps_the_page_the_question_names(tmp_path: Path) -> None:
    def expand(protect: bool) -> tuple[list[str], dict[str, object]]:
        engine = _engine(tmp_path / str(protect), first_rank=6, protect_named=protect)
        try:
            result = engine.retrieve("Virgin Records album Green", "c", top_k=2)
        finally:
            engine.close()
        stage = result.trace.stage("graph")
        assert stage is not None and stage.detail["protect_named"] is protect
        return _titles(result), stage.detail
```

  The engine test's expected titles are filled in after printing the unprotected result once
  (rank 2 must be a page the question names, "Virgin Records", pushed out without protection):
  assert that without protection the named page is gone and `unplaced == 0`, and with it the
  titles equal the unexpanded hits, `placed == []`, `unplaced == 1`, `named >= 1`.

- [ ] **Step 2:** both fail (`named` keyword / `protect_named` unknown).
- [ ] **Step 3: Implement.** `GraphSettings`:

```python
    protect_named: bool = Field(
        default=False,
        description="Never let a placed chunk push a hit about an entity the question names "
        "out of top_k; the lowest unnamed hit gives way, or nothing is placed.",
    )
```

  `_place(..., first_rank: int = 2, named: Callable[[RetrievedChunk], bool] | None = None)`: after
  `merged` is built, when `named` is set restrict it to the hits within `top_k` and the placed chunks,
  then keep in order:

```python
        if named is not None:
            allowed = {hit.chunk.id for hit in hits[:top_k]} | {hit.chunk.id for hit in graph_hits}
            candidates = [hit for hit in merged if hit.chunk.id in allowed]
            flags = [named(hit) for hit in candidates]
            ahead = sum(flags)
            kept: list[RetrievedChunk] = []
            for hit, flag in zip(candidates, flags, strict=True):
                ahead -= flag
                left = top_k - len(kept)
                if left > 0 and (flag or left > ahead):
                    kept.append(hit)
            merged = kept
```

  In `expand`: `named = (lambda hit: named_by(result.trace.original_query,
  hit.chunk.metadata.document_title or "")) if settings.protect_named else None`; pass it to
  `_place`; `landed = {hit.chunk.id for hit in hits}`; `placed_shown = [(n, c) for n, c in placed if
  n.chunk_id in landed]`; if `placed` but none landed, `hits = list(result.hits)` and no candidates;
  detail gains `"protect_named"`, `"named"` (count of final hits for which `named` is true, 0 when
  off) and `"unplaced"` (`len(placed) - len(placed_shown)`), and `"placed"` lists `placed_shown`.
  Docstring item 4: one sentence on `protect_named`.

- [ ] **Step 4:** graph tests pass; full suite passes. **Step 5:** commit "Keep the pages the question
  names when placing graph chunks".

### Task 3: development probe (scratch, not committed)

- [ ] Copy the new `src` into the probe folder; in `probe.py` replace `GATES` by variants `graph`,
  `protect`, `protect+about>=4/6/8`, calling `expander._place(off_hits, hydrated, 5,
  first_rank=gs.first_rank, named=...)` with `named_by(query.text, title)` for the protect variants.
  Run detached for nfcorpus, scifact, musique, hotpotqa (log `probe3.log`, out `out-protect/`), with
  a background wait task and keep-awake.
- [ ] Apply the selection rule; report the table.

### Task 4: evaluation (if a variant qualifies)

- [ ] `benchmarks/configurations/graph/{musique,hotpotqa,scifact,nfcorpus}-protect.toml`: the
  `*-default.toml` runs plus variant `protected` with the chosen settings. Run detached
  (`rag-engine benchmark run ...`), then apply the decision rule.

### Task 5: docs, defaults and PR

- [ ] Configuration guide row and Graph expansion paragraph, CHANGELOG Unreleased, experiment log
  entry, spec result line; defaults changed only if the decision rule passes (then also
  `graph.enabled`). Checks, commit, push, PR; merge on the user's go.
