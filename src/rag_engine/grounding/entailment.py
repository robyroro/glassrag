"""Entailment scoring for citations: does the cited passage entail the sentence that cites it?

A natural language inference (NLI) cross-encoder reads a premise (the cited passage) and a
hypothesis (the answer sentence) and gives probabilities for *entailment*, *neutral* and
*contradiction*. The model runs locally with ONNX Runtime, so no PyTorch is needed: the files
(``config.json``, ``tokenizer.json`` and an ONNX graph) are fetched once from the Hugging Face
Hub into the model cache.

NLI models are trained mostly on single-sentence premises, while a cited chunk is a paragraph.
With ``premise = "sentences"`` the passage is split into windows of ``window_sentences``
consecutive sentences and each window is scored: entailment is the best window's, contradiction
the most contradicting window's (as in SummaC, Laban et al., 2022). ``"passage"`` scores the
passage as one premise, truncated to ``max_length`` tokens.

Scores are model probabilities, not calibrated facts: a high entailment probability means the
model reads the sentence as following from the passage, which is what a citation should satisfy.
"""

from __future__ import annotations

import json
import os
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Protocol

import numpy as np

from rag_engine.chunking.strategies import sentence_spans
from rag_engine.core.errors import ConfigurationError


@dataclass(frozen=True)
class EntailmentScore:
    entailment: float
    contradiction: float
    neutral: float


class EntailmentScorer(Protocol):
    @property
    def model(self) -> str: ...

    def score(self, pairs: Sequence[tuple[str, str]]) -> list[EntailmentScore]:
        """Score ``(premise, hypothesis)`` pairs."""
        ...


def premise_windows(text: str, size: int) -> list[str]:
    """Overlapping windows of ``size`` consecutive sentences (the whole text if it is shorter)."""
    spans = sentence_spans(text, 0, len(text))
    if len(spans) <= size:
        return [text.strip()] if text.strip() else []
    return [text[spans[i][0] : spans[i + size - 1][1]] for i in range(len(spans) - size + 1)]


def _softmax(logits: np.ndarray) -> np.ndarray:
    shifted = logits - logits.max(axis=-1, keepdims=True)
    exp = np.exp(shifted)
    return np.asarray(exp / exp.sum(axis=-1, keepdims=True))


class OnnxEntailment:
    """An NLI cross-encoder exported to ONNX, e.g. ``cross-encoder/nli-deberta-v3-xsmall``."""

    def __init__(
        self,
        model: str,
        *,
        onnx_file: str = "onnx/model.onnx",
        revision: str | None = None,
        cache_dir: Path | None = None,
        max_length: int = 512,
        batch_size: int = 16,
        threads: int | None = None,
        premise: str = "sentences",
        window_sentences: int = 2,
    ) -> None:
        self._model = model
        self._onnx_file = onnx_file
        self._revision = revision
        self._cache_dir = cache_dir
        self._max_length = max_length
        self._batch_size = batch_size
        self._threads = threads
        self._premise = premise
        self._window = window_sentences
        self._session: Any = None
        self._tokenizer: Any = None
        self._labels: dict[str, int] = {}
        self.resolved_revision: str | None = None

    @property
    def model(self) -> str:
        return self._model

    def _load(self) -> None:
        if self._session is not None:
            return
        try:
            import onnxruntime as ort
            from huggingface_hub import hf_hub_download
            from tokenizers import Tokenizer
        except ImportError as exc:  # pragma: no cover - fastembed brings all three
            raise ConfigurationError(
                f"entailment checking needs {exc.name}: install the fastembed extra"
                " (pip install 'rag-engine[fastembed]')"
            ) from exc

        def fetch(name: str) -> str:
            return hf_hub_download(
                self._model,
                name,
                revision=self._revision,
                cache_dir=str(self._cache_dir) if self._cache_dir else None,
            )

        try:
            config_path = fetch("config.json")
            tokenizer_path = fetch("tokenizer.json")
            onnx_path = fetch(self._onnx_file)
        except Exception as exc:
            raise ConfigurationError(
                f"cannot load entailment model {self._model} ({self._onnx_file}): {exc}"
            ) from exc
        config = json.loads(Path(config_path).read_text(encoding="utf-8"))
        id2label = {int(k): str(v).lower() for k, v in config.get("id2label", {}).items()}
        labels = {name: i for i, name in id2label.items()}
        if not {"entailment", "contradiction"} <= set(labels):
            raise ConfigurationError(
                f"{self._model} is not an NLI model: its labels are {sorted(labels)}"
            )
        self._labels = labels
        # The snapshot folder name is the commit the files came from.
        self.resolved_revision = Path(config_path).parent.name
        tokenizer = Tokenizer.from_file(tokenizer_path)
        tokenizer.enable_truncation(max_length=self._max_length, strategy="only_first")
        tokenizer.enable_padding()
        options = ort.SessionOptions()
        threads = self._threads or int(os.environ.get("OMP_NUM_THREADS", "0") or 0)
        if threads:
            options.intra_op_num_threads = threads
        self._session = ort.InferenceSession(onnx_path, options, providers=["CPUExecutionProvider"])
        self._tokenizer = tokenizer

    def _infer(self, pairs: Sequence[tuple[str, str]]) -> np.ndarray:
        """Probabilities of shape ``(len(pairs), labels)``."""
        self._load()
        inputs = {i.name for i in self._session.get_inputs()}
        rows: list[np.ndarray] = []
        for start in range(0, len(pairs), self._batch_size):
            batch = pairs[start : start + self._batch_size]
            encodings = self._tokenizer.encode_batch([(p, h) for p, h in batch])
            feed = {
                "input_ids": np.array([e.ids for e in encodings], dtype=np.int64),
                "attention_mask": np.array([e.attention_mask for e in encodings], dtype=np.int64),
                "token_type_ids": np.array([e.type_ids for e in encodings], dtype=np.int64),
            }
            (logits,) = self._session.run(None, {k: v for k, v in feed.items() if k in inputs})[:1]
            rows.append(_softmax(np.asarray(logits, dtype=np.float64)))
        return np.concatenate(rows) if rows else np.zeros((0, len(self._labels)))

    def score(self, pairs: Sequence[tuple[str, str]]) -> list[EntailmentScore]:
        if not pairs:
            return []
        if self._premise == "passage":
            expanded = list(pairs)
            owners = list(range(len(pairs)))
        else:
            expanded, owners = [], []
            for index, (premise, hypothesis) in enumerate(pairs):
                for window in premise_windows(premise, self._window) or [premise]:
                    expanded.append((window, hypothesis))
                    owners.append(index)
        probabilities = self._infer(expanded)
        entail = self._labels["entailment"]
        contra = self._labels["contradiction"]
        neutral = self._labels.get("neutral")
        best_entail = [0.0] * len(pairs)
        worst_contra = [0.0] * len(pairs)
        neutral_at_best = [0.0] * len(pairs)
        for row, owner in zip(probabilities, owners, strict=True):
            if row[entail] >= best_entail[owner]:
                best_entail[owner] = float(row[entail])
                neutral_at_best[owner] = float(row[neutral]) if neutral is not None else 0.0
            worst_contra[owner] = max(worst_contra[owner], float(row[contra]))
        return [
            EntailmentScore(round(e, 4), round(c, 4), round(n, 4))
            for e, c, n in zip(best_entail, worst_contra, neutral_at_best, strict=True)
        ]
