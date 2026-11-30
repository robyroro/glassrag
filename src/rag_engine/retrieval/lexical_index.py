"""In-memory BM25 index built from a SQLite lexical snapshot and kept current with deltas.

SQLite stays the source of truth (ADR 0002). This module holds a columnar copy of one collection's
postings so a query costs a few vectorized NumPy operations per query term instead of SQL
aggregation over every posting.

The index is built once from a snapshot. Writes made by this process are then applied as deltas
(:meth:`BM25Index.apply`) instead of rebuilding from SQLite:

- Every chunk gets a *position*. ``chunk_ids[p]``, ``lengths[p]`` and ``live[p]`` describe it.
  Removing a chunk only clears ``live[p]``; adding one appends a new position.
- Postings live in *segments*, each in compressed sparse rows by term ID: the postings of term
  ``j`` are ``positions[offsets[j]:offsets[j + 1]]`` with term frequencies ``tfs[...]``. The first
  segment comes from the snapshot; added chunks are buffered and sealed into a new segment on the
  next query. Small segments are merged with their neighbours, and once deltas or dead positions
  reach a quarter of the index everything is compacted into one segment again.
- Collection statistics (live chunk count, total length) are kept up to date, and document
  frequencies are counted over live postings at query time, so scores are exactly what a fresh
  build would give.

Scores are summed over query terms in sorted order. Floating-point addition is not associative, so
a fixed order keeps theoretically equal scores bitwise equal and lets callers break such ties by
chunk ID.
"""

from __future__ import annotations

import threading
from array import array
from collections.abc import Mapping, Sequence
from dataclasses import dataclass

import numpy as np
import numpy.typing as npt

from rag_engine.storage.sqlite import LexicalSnapshot

IntArray = npt.NDArray[np.int64]
PositionArray = npt.NDArray[np.int32]
FloatArray = npt.NDArray[np.float64]

#: An added chunk: its ID and the term frequencies of its index text.
LexicalChunk = tuple[str, Mapping[str, int]]

# Compact everything once deltas or dead positions reach this fraction of the index.
_COMPACT_FRACTION = 0.25
# Seal buffered postings into a segment once this many accumulate, even without a query.
_SEAL_POSTINGS = 1 << 20


@dataclass(frozen=True, slots=True)
class _Segment:
    offsets: IntArray  # one entry per term ID known when the segment was sealed, plus one
    positions: PositionArray
    tfs: FloatArray

    @property
    def postings(self) -> int:
        return len(self.positions)

    @property
    def nbytes(self) -> int:
        return self.offsets.nbytes + self.positions.nbytes + self.tfs.nbytes

    def term_ids(self) -> IntArray:
        counts = np.diff(self.offsets)
        return np.repeat(np.arange(len(counts), dtype=np.int64), counts)

    def postings_of(self, term_id: int) -> tuple[PositionArray, FloatArray] | None:
        if term_id + 1 >= len(self.offsets):
            return None
        start, end = int(self.offsets[term_id]), int(self.offsets[term_id + 1])
        if start == end:
            return None
        return self.positions[start:end], self.tfs[start:end]


def _build_segment(
    term_ids: IntArray, positions: PositionArray, tfs: FloatArray, term_count: int
) -> _Segment:
    # Positions are unique within one term, so the order inside a term does not matter.
    order = np.argsort(term_ids, kind="stable")
    sorted_terms = term_ids[order]
    offsets = np.searchsorted(sorted_terms, np.arange(term_count + 1, dtype=np.int64))
    return _Segment(offsets.astype(np.int64), positions[order], tfs[order])


class BM25Index:
    __slots__ = (
        "_dead",
        "_length_sum",
        "_lengths",
        "_live",
        "_lock",
        "_norm",
        "_norm_avg",
        "_pending_positions",
        "_pending_terms",
        "_pending_tfs",
        "_positions_by_id",
        "_segments",
        "_slots",
        "_terms",
        "_total",
        "b",
        "chunk_ids",
        "k1",
        "revision",
        "vocab",
    )

    def __init__(self, snapshot: LexicalSnapshot, *, k1: float, b: float) -> None:
        self._lock = threading.Lock()
        self.revision = snapshot.revision
        self.k1 = k1
        self.b = b
        self.chunk_ids: list[str] = list(snapshot.chunk_ids)
        self._positions_by_id = {cid: i for i, cid in enumerate(self.chunk_ids)}
        self._slots = len(self.chunk_ids)
        self._lengths = np.asarray(snapshot.lengths, dtype=np.float64)
        self._live = np.ones(self._slots, dtype=np.bool_)
        self._total = self._slots
        self._length_sum = int(sum(snapshot.lengths))
        self._dead = 0
        self._norm: FloatArray = np.empty(0, dtype=np.float64)
        self._norm_avg = -1.0

        vocab: dict[str, int] = {}
        starts: list[int] = []
        positions = np.empty(len(snapshot.postings), dtype=np.int32)
        tfs = np.empty(len(snapshot.postings), dtype=np.float64)
        previous: str | None = None
        lookup = self._positions_by_id
        for i, (term, chunk_id, tf) in enumerate(snapshot.postings):
            if term != previous:
                vocab[term] = len(starts)
                starts.append(i)
                previous = term
            positions[i] = lookup[chunk_id]
            tfs[i] = tf
        starts.append(len(snapshot.postings))
        self.vocab = vocab
        self._terms: list[str] = list(vocab)
        self._segments = [_Segment(np.asarray(starts, dtype=np.int64), positions, tfs)]
        self._pending_terms = array("q")
        self._pending_positions = array("i")
        self._pending_tfs = array("d")

    # -- introspection ------------------------------------------------------

    @property
    def size(self) -> int:
        """Number of live chunks."""
        return self._total

    @property
    def postings_count(self) -> int:
        """Stored postings, including those of removed chunks not yet compacted away."""
        return sum(s.postings for s in self._segments) + len(self._pending_positions)

    @property
    def segment_count(self) -> int:
        return len(self._segments)

    @property
    def dead_fraction(self) -> float:
        return self._dead / self._slots if self._slots else 0.0

    @property
    def nbytes(self) -> int:
        """Bytes held in NumPy arrays (excludes the chunk-ID and vocabulary strings)."""
        arrays = self._lengths.nbytes + self._live.nbytes + self._norm.nbytes
        return arrays + sum(s.nbytes for s in self._segments)

    def document_frequency(self, term: str) -> int:
        with self._lock:
            self._maintain()
            j = self.vocab.get(term)
            return 0 if j is None else sum(len(p) for p, _ in self._live_postings(j))

    # -- updates ------------------------------------------------------------

    def apply(
        self, revision: int, *, added: Sequence[LexicalChunk], removed: Sequence[str]
    ) -> None:
        """Apply one write: remove chunks by ID, then add chunks (replacing any live same ID).

        The caller guarantees that ``revision`` directly follows :attr:`revision`, i.e. that no
        other write happened in between.
        """
        with self._lock:
            for chunk_id in removed:
                self._remove(chunk_id)
            for chunk_id, term_frequencies in added:
                self._remove(chunk_id)
                position = self._append_chunk(chunk_id, sum(term_frequencies.values()))
                for term, tf in term_frequencies.items():
                    term_id = self.vocab.get(term)
                    if term_id is None:
                        term_id = self.vocab[term] = len(self._terms)
                        self._terms.append(term)
                    self._pending_terms.append(term_id)
                    self._pending_positions.append(position)
                    self._pending_tfs.append(tf)
            self.revision = revision
            if len(self._pending_positions) >= _SEAL_POSTINGS:
                self._maintain()

    def _remove(self, chunk_id: str) -> None:
        position = self._positions_by_id.pop(chunk_id, None)
        if position is None:
            return
        self._live[position] = False
        self._total -= 1
        self._length_sum -= int(self._lengths[position])
        self._dead += 1

    def _append_chunk(self, chunk_id: str, length: int) -> int:
        position = self._slots
        if position == len(self._lengths):
            capacity = max(16, 2 * position)
            self._lengths = np.resize(self._lengths, capacity)
            self._live = np.resize(self._live, capacity)
        self._lengths[position] = length
        self._live[position] = True
        self._slots += 1
        self.chunk_ids.append(chunk_id)
        self._positions_by_id[chunk_id] = position
        self._total += 1
        self._length_sum += length
        return position

    # -- segment maintenance ------------------------------------------------

    def _maintain(self) -> None:
        """Seal buffered postings, merge small segments and compact when worthwhile."""
        if self._pending_positions:
            self._segments.append(
                _build_segment(
                    np.frombuffer(self._pending_terms, dtype=np.int64).copy(),
                    np.frombuffer(self._pending_positions, dtype=np.int32).copy(),
                    np.frombuffer(self._pending_tfs, dtype=np.float64).copy(),
                    len(self._terms),
                )
            )
            self._pending_terms = array("q")
            self._pending_positions = array("i")
            self._pending_tfs = array("d")
            # Keep delta segment sizes roughly geometric: O(log n) segments, cheap merges.
            segments = self._segments
            while len(segments) > 2 and segments[-2].postings <= 2 * segments[-1].postings:
                segments[-2:] = [self._merge(segments[-2:])]
        base = self._segments[0].postings
        deltas = sum(s.postings for s in self._segments[1:])
        if deltas > _COMPACT_FRACTION * base or self.dead_fraction > _COMPACT_FRACTION:
            self._compact()

    def _merge(self, segments: Sequence[_Segment]) -> _Segment:
        """Merge segments into one, dropping postings of removed chunks; positions are kept."""
        terms = np.concatenate([s.term_ids() for s in segments])
        positions = np.concatenate([s.positions for s in segments])
        tfs = np.concatenate([s.tfs for s in segments])
        keep = self._live[positions]
        return _build_segment(terms[keep], positions[keep], tfs[keep], len(self._terms))

    def _compact(self) -> None:
        """Rewrite the index as one segment over live chunks and terms only."""
        keep = np.flatnonzero(self._live[: self._slots])
        new_position = np.full(self._slots, -1, dtype=np.int32)
        new_position[keep] = np.arange(len(keep), dtype=np.int32)
        merged = self._merge(self._segments)

        term_ids = merged.term_ids()
        used = np.flatnonzero(np.diff(merged.offsets))
        new_term = np.full(len(self._terms), -1, dtype=np.int64)
        new_term[used] = np.arange(len(used), dtype=np.int64)
        self._terms = [self._terms[j] for j in used.tolist()]
        self.vocab = {term: j for j, term in enumerate(self._terms)}
        self._segments = [
            _build_segment(
                new_term[term_ids], new_position[merged.positions], merged.tfs, len(self._terms)
            )
        ]

        self.chunk_ids = [self.chunk_ids[i] for i in keep.tolist()]
        self._positions_by_id = {cid: i for i, cid in enumerate(self.chunk_ids)}
        self._lengths = self._lengths[keep]
        self._live = np.ones(len(keep), dtype=np.bool_)
        self._slots = len(keep)
        self._dead = 0
        self._norm_avg = -1.0

    # -- search -------------------------------------------------------------

    def _live_postings(self, term_id: int) -> list[tuple[PositionArray, FloatArray]]:
        parts = []
        for segment in self._segments:
            found = segment.postings_of(term_id)
            if found is None:
                continue
            positions, tfs = found
            if self._dead:
                alive = self._live[positions]
                positions, tfs = positions[alive], tfs[alive]
            if len(positions):
                parts.append((positions, tfs))
        return parts

    def _length_norm(self, avg_length: float) -> FloatArray:
        if self._norm_avg != avg_length or len(self._norm) != self._slots:
            lengths = self._lengths[: self._slots]
            self._norm = self.k1 * (1.0 - self.b + self.b * lengths / avg_length)
            self._norm_avg = avg_length
        return self._norm

    def search(
        self,
        terms: Sequence[str],
        limit: int,
        allowed_ids: Sequence[str] | None = None,
    ) -> list[tuple[str, float]]:
        """Score ``terms`` (already de-duplicated) and return up to ``limit`` best hits.

        With ``allowed_ids``, only those chunks can be returned (metadata filters). Ties are not
        broken here; the caller sorts by (score desc, chunk ID). Every chunk whose score equals
        the ``limit``-th best is returned so that tie-breaking stays exact.
        """
        with self._lock:
            self._maintain()
            if limit <= 0 or not self._total:
                return []
            total = self._total
            avg_length = (self._length_sum / total) or 1.0
            norm = self._length_norm(avg_length)
            k1_plus_1 = self.k1 + 1.0
            scores = np.zeros(self._slots, dtype=np.float64)
            matched = False
            for term in sorted(terms):
                term_id = self.vocab.get(term)
                if term_id is None:
                    continue
                parts = self._live_postings(term_id)
                df = sum(len(p) for p, _ in parts)
                if not df:
                    continue
                idf = np.log1p((total - df + 0.5) / (df + 0.5))
                for positions, tfs in parts:
                    # Positions are unique within one term, so fancy-index += is exact.
                    scores[positions] += idf * (tfs * k1_plus_1 / (tfs + norm[positions]))
                matched = True
            if not matched:
                return []
            # Every matched chunk has a strictly positive score: idf > 0 and tf >= 1.
            candidates = np.flatnonzero(scores > 0.0)
            if allowed_ids is not None:
                # Built after _maintain(), so positions match the current layout.
                allowed = np.zeros(self._slots, dtype=np.bool_)
                lookup = self._positions_by_id
                allowed[[lookup[cid] for cid in allowed_ids if cid in lookup]] = True
                candidates = candidates[allowed[candidates]]
            if len(candidates) > limit:
                selected = scores[candidates]
                cutoff = np.partition(selected, len(selected) - limit)[len(selected) - limit]
                candidates = candidates[selected >= cutoff]
            ids = self.chunk_ids
            return [(ids[i], float(scores[i])) for i in candidates.tolist()]
