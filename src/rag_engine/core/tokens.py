"""Token counting used for chunk sizing and context budgets.

The default :class:`RegexTokenCounter` counts words and punctuation marks. It needs no model files
and is deterministic, but it undercounts relative to subword tokenizers (typically by 20-40% for
English prose). Use :class:`HuggingFaceTokenCounter` when budgets must match a specific model.
"""

from __future__ import annotations

import re
from functools import cached_property
from typing import Any

from rag_engine.core.errors import ConfigurationError, DependencyMissingError

# Words (including digits/underscores in any script) or single non-space symbols.
_TOKEN_RE = re.compile(r"\w+|[^\w\s]", re.UNICODE)


class RegexTokenCounter:
    name = "regex"

    def count(self, text: str) -> int:
        return sum(1 for _ in _TOKEN_RE.finditer(text))

    def spans(self, text: str) -> list[tuple[int, int]]:
        return [m.span() for m in _TOKEN_RE.finditer(text)]


class HuggingFaceTokenCounter:
    """Counts tokens with a Hugging Face ``tokenizers`` tokenizer (installed with fastembed)."""

    def __init__(self, tokenizer_name: str) -> None:
        self._tokenizer_name = tokenizer_name
        self.name = f"hf:{tokenizer_name}"

    @cached_property
    def _tokenizer(self) -> Any:
        try:
            from tokenizers import Tokenizer
        except ImportError as exc:
            raise DependencyMissingError("tokenizers", "fastembed") from exc
        try:
            return Tokenizer.from_pretrained(self._tokenizer_name)
        except Exception as exc:
            raise ConfigurationError(
                f"could not load tokenizer '{self._tokenizer_name}': {exc}"
            ) from exc

    def count(self, text: str) -> int:
        return len(self._tokenizer.encode(text, add_special_tokens=False).ids)

    def spans(self, text: str) -> list[tuple[int, int]]:
        offsets = self._tokenizer.encode(text, add_special_tokens=False).offsets
        return [(int(start), int(end)) for start, end in offsets if end > start]


def build_token_counter(name: str) -> RegexTokenCounter | HuggingFaceTokenCounter:
    if name == "regex":
        return RegexTokenCounter()
    if name.startswith("hf:"):
        return HuggingFaceTokenCounter(name.removeprefix("hf:"))
    raise ConfigurationError(f"unknown token counter '{name}' (expected 'regex' or 'hf:<name>')")
