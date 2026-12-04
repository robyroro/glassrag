"""Generation provider adapters: Ollama, OpenAI, OpenAI-compatible servers (vLLM, llama.cpp),
Anthropic and Gemini."""

from __future__ import annotations

import json
import time
from collections.abc import Iterator, Sequence
from typing import Any
from urllib.parse import quote, urlsplit, urlunsplit

from rag_engine.core.errors import GenerationError
from rag_engine.core.models import (
    ChatMessage,
    GenerationChunk,
    GenerationOptions,
    GenerationResult,
    TokenUsage,
)
from rag_engine.generation.http import HTTPProvider, parse_sse_data


def _ms(start: float) -> float:
    return round((time.perf_counter() - start) * 1000.0, 3)


class OllamaProvider(HTTPProvider):
    """Local inference through the Ollama HTTP API (``/api/chat``)."""

    provider = "ollama"
    DEFAULT_URL = "http://127.0.0.1:11434"

    def __init__(self, *, think: bool | None = None, **kwargs: Any) -> None:
        super().__init__(**kwargs)
        self._think = think

    def _payload(
        self, messages: Sequence[ChatMessage], options: GenerationOptions, stream: bool
    ) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "model": self.model,
            "messages": [m.model_dump() for m in messages],
            "stream": stream,
            "options": {"temperature": options.temperature, "num_predict": options.max_tokens},
        }
        if options.stop:
            payload["options"]["stop"] = list(options.stop)
        if options.response_format == "json":
            payload["format"] = "json"
        if self._think is not None:
            payload["think"] = self._think
        return payload

    @staticmethod
    def _usage(body: dict[str, Any]) -> TokenUsage:
        return TokenUsage(
            prompt_tokens=body.get("prompt_eval_count"), completion_tokens=body.get("eval_count")
        )

    def generate(
        self, messages: Sequence[ChatMessage], options: GenerationOptions
    ) -> GenerationResult:
        start = time.perf_counter()
        body = self.post_json("/api/chat", self._payload(messages, options, stream=False))
        try:
            text = body["message"]["content"]
        except (KeyError, TypeError) as exc:
            raise GenerationError(self.provider, "protocol", "unexpected response shape") from exc
        return GenerationResult(
            text=text,
            provider=self.provider,
            model=body.get("model", self.model),
            usage=self._usage(body),
            finish_reason=body.get("done_reason"),
            latency_ms=_ms(start),
        )

    def stream(
        self, messages: Sequence[ChatMessage], options: GenerationOptions
    ) -> Iterator[GenerationChunk]:
        with self.stream_lines("/api/chat", self._payload(messages, options, stream=True)) as lines:
            for line in lines:
                if not line.strip():
                    continue
                try:
                    body = json.loads(line)
                except ValueError as exc:
                    raise GenerationError(self.provider, "protocol", "invalid stream line") from exc
                if "error" in body:
                    raise GenerationError(self.provider, "server", str(body["error"])[:300])
                text = (body.get("message") or {}).get("content", "")
                if body.get("done"):
                    yield GenerationChunk(
                        text=text,
                        done=True,
                        usage=self._usage(body),
                        finish_reason=body.get("done_reason"),
                    )
                    return
                if text:
                    yield GenerationChunk(text=text)

    def health(self) -> tuple[bool, str]:
        try:
            body = self.get_json("/api/tags")
        except GenerationError as exc:
            return False, str(exc)
        names = {m.get("name") for m in body.get("models", [])} | {
            m.get("model") for m in body.get("models", [])
        }
        wanted = self.model if ":" in self.model else f"{self.model}:latest"
        if wanted in names or self.model in names:
            return True, f"model '{self.model}' is available"
        return (
            False,
            f"Ollama is running but model '{self.model}' is not pulled "
            f"(run: ollama pull {self.model})",
        )


class OpenAIChatProvider(HTTPProvider):
    """OpenAI Chat Completions API and servers implementing it (vLLM, llama.cpp, LM Studio)."""

    provider = "openai"
    DEFAULT_URL = "https://api.openai.com/v1"

    def __init__(
        self, *, compatible: bool = False, include_usage: bool | None = None, **kwargs: Any
    ) -> None:
        super().__init__(**kwargs)
        self._compatible = compatible
        # OpenAI reports streamed usage only when asked; not every compatible server accepts it.
        self._include_usage = (not compatible) if include_usage is None else include_usage
        if compatible and self.provider == "openai":
            self.provider = "openai_compatible"

    def _payload(
        self, messages: Sequence[ChatMessage], options: GenerationOptions, stream: bool
    ) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "model": self.model,
            "messages": [m.model_dump() for m in messages],
            "temperature": options.temperature,
            "stream": stream,
        }
        # OpenAI's current API uses max_completion_tokens; most compatible servers use max_tokens.
        payload["max_tokens" if self._compatible else "max_completion_tokens"] = options.max_tokens
        if options.stop:
            payload["stop"] = list(options.stop)
        if options.response_format == "json":
            payload["response_format"] = {"type": "json_object"}
        if stream and self._include_usage:
            payload["stream_options"] = {"include_usage": True}
        return payload

    @staticmethod
    def _usage(body: dict[str, Any]) -> TokenUsage:
        usage = body.get("usage") or {}
        return TokenUsage(
            prompt_tokens=usage.get("prompt_tokens"),
            completion_tokens=usage.get("completion_tokens"),
        )

    def generate(
        self, messages: Sequence[ChatMessage], options: GenerationOptions
    ) -> GenerationResult:
        start = time.perf_counter()
        body = self.post_json("/chat/completions", self._payload(messages, options, stream=False))
        try:
            choice = body["choices"][0]
            text = choice["message"].get("content") or ""
        except (KeyError, IndexError, TypeError, AttributeError) as exc:
            raise GenerationError(self.provider, "protocol", "unexpected response shape") from exc
        return GenerationResult(
            text=text,
            provider=self.provider,
            model=body.get("model", self.model),
            usage=self._usage(body),
            finish_reason=choice.get("finish_reason"),
            latency_ms=_ms(start),
        )

    def stream(
        self, messages: Sequence[ChatMessage], options: GenerationOptions
    ) -> Iterator[GenerationChunk]:
        finish: str | None = None
        usage: TokenUsage | None = None
        with self.stream_lines(
            "/chat/completions", self._payload(messages, options, stream=True)
        ) as lines:
            for _, data in parse_sse_data(lines):
                if not isinstance(data, dict):
                    continue
                if data.get("error"):
                    raise GenerationError(self.provider, "server", str(data["error"])[:300])
                if data.get("usage"):
                    usage = self._usage(data)
                for choice in data.get("choices") or []:
                    delta = (choice.get("delta") or {}).get("content")
                    if delta:
                        yield GenerationChunk(text=delta)
                    finish = choice.get("finish_reason") or finish
        yield GenerationChunk(done=True, usage=usage, finish_reason=finish)

    def health(self) -> tuple[bool, str]:
        try:
            self.get_json("/models")
        except GenerationError as exc:
            return False, str(exc)
        return True, f"endpoint {self.base_url} reachable"


def _model_ids(body: Any) -> list[str]:
    data = body.get("data") if isinstance(body, dict) else None
    return [str(m.get("id")) for m in data or [] if isinstance(m, dict) and m.get("id")]


class VLLMProvider(OpenAIChatProvider):
    """A vLLM server's OpenAI-compatible API. Streams report token usage."""

    provider = "vllm"
    DEFAULT_URL = "http://127.0.0.1:8000/v1"

    def __init__(self, **kwargs: Any) -> None:
        super().__init__(compatible=True, include_usage=True, **kwargs)

    def health(self) -> tuple[bool, str]:
        try:
            served = _model_ids(self.get_json("/models"))
        except GenerationError as exc:
            return False, str(exc)
        if self.model in served:
            return True, f"vLLM serves '{self.model}'"
        listed = ", ".join(served) or "none"
        return False, f"vLLM does not serve '{self.model}' (served: {listed})"


class LlamaCppProvider(OpenAIChatProvider):
    """The llama.cpp server (``llama-server``). It serves one model; ``model`` is a label."""

    provider = "llamacpp"
    DEFAULT_URL = "http://127.0.0.1:8080/v1"

    def __init__(self, **kwargs: Any) -> None:
        super().__init__(compatible=True, include_usage=False, **kwargs)

    def _root(self, path: str) -> str:
        """An absolute URL at the server root: ``/health`` is not under ``/v1``."""
        parts = urlsplit(self.base_url)
        base = parts.path.rstrip("/")
        base = base[: -len("/v1")] if base.endswith("/v1") else base
        return urlunsplit((parts.scheme, parts.netloc, base + path, "", ""))

    def health(self) -> tuple[bool, str]:
        try:
            self.get_json(self._root("/health"))
        except GenerationError as exc:
            if exc.status_code == 503:
                return False, "llama.cpp server is loading the model"
            return False, str(exc)
        return True, f"llama.cpp server at {self.base_url} is ready"


class GeminiProvider(HTTPProvider):
    """Google's Gemini API (``generateContent``), authenticated with an API key header."""

    provider = "gemini"
    DEFAULT_URL = "https://generativelanguage.googleapis.com"

    def __init__(self, *, model: str, **kwargs: Any) -> None:
        super().__init__(model=model.removeprefix("models/"), **kwargs)

    def _path(self, method: str) -> str:
        return f"/v1beta/models/{quote(self.model, safe='')}:{method}"

    def _payload(
        self, messages: Sequence[ChatMessage], options: GenerationOptions
    ) -> dict[str, Any]:
        system = "\n\n".join(m.content for m in messages if m.role == "system")
        config: dict[str, Any] = {
            "temperature": options.temperature,
            "maxOutputTokens": options.max_tokens,
        }
        if options.stop:
            config["stopSequences"] = list(options.stop)
        if options.response_format == "json":
            config["responseMimeType"] = "application/json"
        payload: dict[str, Any] = {
            "contents": [
                {
                    "role": "model" if m.role == "assistant" else "user",
                    "parts": [{"text": m.content}],
                }
                for m in messages
                if m.role != "system"
            ],
            "generationConfig": config,
        }
        if system:
            payload["systemInstruction"] = {"parts": [{"text": system}]}
        return payload

    def _read(self, body: Any) -> tuple[str, str | None, TokenUsage | None]:
        """Text, finish reason and usage of one response (or one streamed chunk)."""
        if not isinstance(body, dict):
            raise GenerationError(self.provider, "protocol", "unexpected response shape")
        if body.get("error"):
            error = body["error"]
            message = error.get("message", error) if isinstance(error, dict) else error
            raise GenerationError(self.provider, "server", str(message)[:300])
        candidates = body.get("candidates") or []
        blocked = (body.get("promptFeedback") or {}).get("blockReason")
        if blocked and not candidates:
            raise GenerationError(
                self.provider, "bad_request", f"the prompt was blocked ({blocked})"
            )
        text = ""
        finish: str | None = None
        if candidates:
            candidate = candidates[0]
            if not isinstance(candidate, dict):
                raise GenerationError(self.provider, "protocol", "unexpected response shape")
            parts = (candidate.get("content") or {}).get("parts") or []
            text = "".join(
                str(p.get("text", ""))
                for p in parts
                if isinstance(p, dict) and not p.get("thought")
            )
            finish = candidate.get("finishReason")
        meta = body.get("usageMetadata")
        usage = (
            TokenUsage(
                prompt_tokens=meta.get("promptTokenCount"),
                completion_tokens=meta.get("candidatesTokenCount"),
            )
            if isinstance(meta, dict)
            else None
        )
        return text, finish, usage

    def generate(
        self, messages: Sequence[ChatMessage], options: GenerationOptions
    ) -> GenerationResult:
        start = time.perf_counter()
        body = self.post_json(self._path("generateContent"), self._payload(messages, options))
        text, finish, usage = self._read(body)
        return GenerationResult(
            text=text,
            provider=self.provider,
            model=body.get("modelVersion", self.model),
            usage=usage or TokenUsage(),
            finish_reason=finish,
            latency_ms=_ms(start),
        )

    def stream(
        self, messages: Sequence[ChatMessage], options: GenerationOptions
    ) -> Iterator[GenerationChunk]:
        finish: str | None = None
        usage: TokenUsage | None = None
        path = self._path("streamGenerateContent") + "?alt=sse"
        with self.stream_lines(path, self._payload(messages, options)) as lines:
            for _, data in parse_sse_data(lines):
                text, chunk_finish, chunk_usage = self._read(data)
                if text:
                    yield GenerationChunk(text=text)
                finish = chunk_finish or finish
                usage = chunk_usage or usage
        yield GenerationChunk(done=True, usage=usage, finish_reason=finish)

    def health(self) -> tuple[bool, str]:
        try:
            self.get_json(f"/v1beta/models/{quote(self.model, safe='')}")
        except GenerationError as exc:
            return False, str(exc)
        return True, f"Gemini model '{self.model}' is available"


class AnthropicProvider(HTTPProvider):
    """Anthropic Messages API."""

    provider = "anthropic"
    DEFAULT_URL = "https://api.anthropic.com"
    API_VERSION = "2023-06-01"

    def _payload(
        self, messages: Sequence[ChatMessage], options: GenerationOptions, stream: bool
    ) -> dict[str, Any]:
        if options.response_format == "json":
            raise GenerationError(
                self.provider,
                "bad_request",
                "JSON response format is not supported by this adapter",
            )
        system = "\n\n".join(m.content for m in messages if m.role == "system")
        payload: dict[str, Any] = {
            "model": self.model,
            "max_tokens": options.max_tokens,
            "temperature": options.temperature,
            "messages": [m.model_dump() for m in messages if m.role != "system"],
            "stream": stream,
        }
        if system:
            payload["system"] = system
        if options.stop:
            payload["stop_sequences"] = list(options.stop)
        return payload

    def generate(
        self, messages: Sequence[ChatMessage], options: GenerationOptions
    ) -> GenerationResult:
        start = time.perf_counter()
        body = self.post_json("/v1/messages", self._payload(messages, options, stream=False))
        try:
            text = "".join(
                block.get("text", "") for block in body["content"] if block.get("type") == "text"
            )
        except (KeyError, TypeError, AttributeError) as exc:
            raise GenerationError(self.provider, "protocol", "unexpected response shape") from exc
        usage = body.get("usage") or {}
        return GenerationResult(
            text=text,
            provider=self.provider,
            model=body.get("model", self.model),
            usage=TokenUsage(
                prompt_tokens=usage.get("input_tokens"),
                completion_tokens=usage.get("output_tokens"),
            ),
            finish_reason=body.get("stop_reason"),
            latency_ms=_ms(start),
        )

    def stream(
        self, messages: Sequence[ChatMessage], options: GenerationOptions
    ) -> Iterator[GenerationChunk]:
        prompt_tokens: int | None = None
        completion_tokens: int | None = None
        finish: str | None = None
        with self.stream_lines(
            "/v1/messages", self._payload(messages, options, stream=True)
        ) as lines:
            for _, data in parse_sse_data(lines):
                if not isinstance(data, dict):
                    continue
                kind = data.get("type")
                if kind == "error":
                    error = data.get("error") or {}
                    raise GenerationError(
                        self.provider, "server", str(error.get("message", error))[:300]
                    )
                if kind == "message_start":
                    prompt_tokens = ((data.get("message") or {}).get("usage") or {}).get(
                        "input_tokens"
                    )
                elif kind == "content_block_delta":
                    delta = data.get("delta") or {}
                    if delta.get("type") == "text_delta" and delta.get("text"):
                        yield GenerationChunk(text=delta["text"])
                elif kind == "message_delta":
                    completion_tokens = (data.get("usage") or {}).get(
                        "output_tokens", completion_tokens
                    )
                    finish = (data.get("delta") or {}).get("stop_reason", finish)
                elif kind == "message_stop":
                    break
        yield GenerationChunk(
            done=True,
            usage=TokenUsage(prompt_tokens=prompt_tokens, completion_tokens=completion_tokens),
            finish_reason=finish,
        )

    def health(self) -> tuple[bool, str]:
        try:
            self.get_json("/v1/models")
        except GenerationError as exc:
            return False, str(exc)
        return True, "Anthropic API reachable"
