"""Provider adapters against mocked HTTP transports (no network, no API keys)."""

from __future__ import annotations

import json
from collections.abc import Callable

import httpx
import pytest

from rag_engine.config import GenerationSettings, load_settings
from rag_engine.core.errors import ConfigurationError, GenerationError
from rag_engine.core.models import ChatMessage, GenerationOptions
from rag_engine.factory import build_generator
from rag_engine.generation.providers import AnthropicProvider, OllamaProvider, OpenAIChatProvider

MESSAGES = [ChatMessage(role="system", content="rules"), ChatMessage(role="user", content="hi")]
OPTIONS = GenerationOptions(temperature=0.1, max_tokens=50)
Handler = Callable[[httpx.Request], httpx.Response]


def transport(handler: Handler) -> httpx.MockTransport:
    return httpx.MockTransport(handler)


class TestOllama:
    def test_generate_payload_and_usage(self) -> None:
        seen: dict[str, object] = {}

        def handler(request: httpx.Request) -> httpx.Response:
            seen.update(json.loads(request.content))
            return httpx.Response(
                200,
                json={
                    "model": "m",
                    "message": {"content": "ok [1]"},
                    "done_reason": "stop",
                    "prompt_eval_count": 7,
                    "eval_count": 3,
                },
            )

        provider = OllamaProvider(
            model="m", base_url="http://127.0.0.1:11434", transport=transport(handler)
        )
        result = provider.generate(MESSAGES, OPTIONS)
        assert (
            result.text == "ok [1]"
            and result.usage.prompt_tokens == 7
            and result.usage.completion_tokens == 3
        )
        assert seen["stream"] is False
        assert seen["options"] == {"temperature": 0.1, "num_predict": 50}
        assert not provider.is_remote

    def test_stream(self) -> None:
        lines = [
            {"message": {"content": "Hel"}, "done": False},
            {"message": {"content": "lo"}, "done": False},
            {"message": {"content": ""}, "done": True, "done_reason": "stop", "eval_count": 2},
        ]
        body = "\n".join(json.dumps(line) for line in lines)
        provider = OllamaProvider(
            model="m",
            base_url="http://localhost:11434",
            transport=transport(lambda r: httpx.Response(200, text=body)),
        )
        chunks = list(provider.stream(MESSAGES, OPTIONS))
        assert "".join(c.text for c in chunks) == "Hello"
        assert (
            chunks[-1].done
            and chunks[-1].usage is not None
            and chunks[-1].usage.completion_tokens == 2
        )

    def test_health_reports_missing_model(self) -> None:
        handler = lambda r: httpx.Response(200, json={"models": [{"name": "other:latest"}]})  # noqa: E731
        provider = OllamaProvider(
            model="qwen2.5:3b", base_url="http://localhost:11434", transport=transport(handler)
        )
        healthy, detail = provider.health()
        assert not healthy and "ollama pull qwen2.5:3b" in detail


class TestOpenAI:
    def test_generate(self) -> None:
        def handler(request: httpx.Request) -> httpx.Response:
            body = json.loads(request.content)
            assert request.url.path == "/v1/chat/completions"
            assert body["max_completion_tokens"] == 50 and "max_tokens" not in body
            assert request.headers["authorization"] == "Bearer secret-token"
            return httpx.Response(
                200,
                json={
                    "model": "gpt",
                    "choices": [{"message": {"content": "hi"}, "finish_reason": "stop"}],
                    "usage": {"prompt_tokens": 4, "completion_tokens": 1},
                },
            )

        provider = OpenAIChatProvider(
            model="gpt",
            base_url="https://api.openai.com/v1",
            headers={"Authorization": "Bearer secret-token"},
            transport=transport(handler),
        )
        result = provider.generate(MESSAGES, OPTIONS)
        assert result.text == "hi" and result.usage.prompt_tokens == 4
        assert provider.is_remote

    def test_compatible_uses_max_tokens_and_streams_sse(self) -> None:
        sse = (
            'data: {"choices":[{"delta":{"content":"A"}}]}\n\n'
            'data: {"choices":[{"delta":{"content":"B"},"finish_reason":"stop"}]}\n\n'
            "data: [DONE]\n\n"
        )

        def handler(request: httpx.Request) -> httpx.Response:
            body = json.loads(request.content)
            assert body["max_tokens"] == 50 and "stream_options" not in body
            return httpx.Response(200, text=sse)

        provider = OpenAIChatProvider(
            compatible=True,
            model="local",
            base_url="http://localhost:8080/v1",
            transport=transport(handler),
        )
        chunks = list(provider.stream(MESSAGES, OPTIONS))
        assert "".join(c.text for c in chunks) == "AB" and chunks[-1].finish_reason == "stop"
        assert provider.provider == "openai_compatible"


class TestAnthropic:
    def test_system_prompt_is_separated(self) -> None:
        def handler(request: httpx.Request) -> httpx.Response:
            body = json.loads(request.content)
            assert body["system"] == "rules"
            assert [m["role"] for m in body["messages"]] == ["user"]
            return httpx.Response(
                200,
                json={
                    "model": "c",
                    "content": [{"type": "text", "text": "answer"}],
                    "stop_reason": "end_turn",
                    "usage": {"input_tokens": 9, "output_tokens": 2},
                },
            )

        provider = AnthropicProvider(
            model="c", base_url="https://api.anthropic.com", transport=transport(handler)
        )
        result = provider.generate(MESSAGES, OPTIONS)
        assert result.text == "answer" and result.usage.prompt_tokens == 9

    def test_stream_events(self) -> None:
        sse = (
            'event: message_start\ndata: {"type":"message_start","message":{"usage":{"input_tokens":5}}}\n\n'
            'event: content_block_delta\ndata: {"type":"content_block_delta","delta":{"type":"text_delta","text":"Hi"}}\n\n'
            'event: message_delta\ndata: {"type":"message_delta","delta":{"stop_reason":"end_turn"},"usage":{"output_tokens":1}}\n\n'
            'event: message_stop\ndata: {"type":"message_stop"}\n\n'
        )
        provider = AnthropicProvider(
            model="c",
            base_url="https://api.anthropic.com",
            transport=transport(lambda r: httpx.Response(200, text=sse)),
        )
        chunks = list(provider.stream(MESSAGES, OPTIONS))
        assert chunks[0].text == "Hi"
        assert (
            chunks[-1].usage is not None
            and chunks[-1].usage.prompt_tokens == 5
            and chunks[-1].finish_reason == "end_turn"
        )

    def test_json_format_not_supported(self) -> None:
        provider = AnthropicProvider(model="c", base_url="https://api.anthropic.com")
        with pytest.raises(GenerationError):
            provider.generate(MESSAGES, GenerationOptions(response_format="json"))


class TestErrorsAndRetries:
    def test_retry_then_succeed(self) -> None:
        calls = {"n": 0}
        sleeps: list[float] = []

        def handler(request: httpx.Request) -> httpx.Response:
            calls["n"] += 1
            if calls["n"] < 3:
                return httpx.Response(503, json={"error": {"message": "busy"}})
            return httpx.Response(200, json={"message": {"content": "ok"}})

        provider = OllamaProvider(
            model="m",
            base_url="http://localhost:1",
            max_retries=2,
            transport=transport(handler),
            sleep=sleeps.append,
        )
        assert provider.generate(MESSAGES, OPTIONS).text == "ok"
        assert calls["n"] == 3 and len(sleeps) == 2

    def test_retry_after_header_is_respected(self) -> None:
        sleeps: list[float] = []
        responses = iter(
            [
                httpx.Response(429, headers={"retry-after": "3"}),
                httpx.Response(200, json={"message": {"content": "ok"}}),
            ]
        )
        provider = OllamaProvider(
            model="m",
            base_url="http://localhost:1",
            transport=transport(lambda r: next(responses)),
            sleep=sleeps.append,
        )
        provider.generate(MESSAGES, OPTIONS)
        assert sleeps == [3.0]

    @pytest.mark.parametrize(
        ("status", "kind", "retryable"),
        [
            (401, "auth", False),
            (400, "bad_request", False),
            (429, "rate_limit", True),
            (500, "server", True),
            (504, "timeout", True),
        ],
    )
    def test_status_normalization(self, status: int, kind: str, retryable: bool) -> None:
        provider = OllamaProvider(
            model="m",
            base_url="http://localhost:1",
            max_retries=0,
            transport=transport(lambda r: httpx.Response(status, json={"error": "x"})),
        )
        with pytest.raises(GenerationError) as info:
            provider.generate(MESSAGES, OPTIONS)
        assert (
            info.value.kind == kind
            and info.value.retryable is retryable
            and info.value.status_code == status
        )

    def test_connection_failure_is_unavailable(self) -> None:
        def handler(request: httpx.Request) -> httpx.Response:
            raise httpx.ConnectError("refused")

        provider = OllamaProvider(
            model="m", base_url="http://localhost:1", max_retries=0, transport=transport(handler)
        )
        with pytest.raises(GenerationError) as info:
            provider.generate(MESSAGES, OPTIONS)
        assert info.value.kind == "unavailable"

    def test_errors_never_contain_credentials(self) -> None:
        provider = OpenAIChatProvider(
            model="gpt",
            base_url="https://api.openai.com/v1",
            headers={"Authorization": "Bearer sk-supersecretvalue123"},
            max_retries=0,
            transport=transport(
                lambda r: httpx.Response(
                    401, json={"error": {"message": "Incorrect API key provided"}}
                )
            ),
        )
        with pytest.raises(GenerationError) as info:
            provider.generate(MESSAGES, OPTIONS)
        assert "sk-supersecret" not in str(info.value)


class TestFactory:
    def test_remote_provider_requires_opt_in(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setenv("OPENAI_API_KEY", "sk-test")
        with pytest.raises(ConfigurationError, match="allow_remote"):
            build_generator(GenerationSettings(provider="openai", model="gpt"))
        provider = build_generator(
            GenerationSettings(provider="openai", model="gpt", allow_remote=True)
        )
        assert provider is not None and provider.is_remote

    def test_missing_key(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
        with pytest.raises(ConfigurationError, match="ANTHROPIC_API_KEY"):
            build_generator(GenerationSettings(provider="anthropic", model="c", allow_remote=True))

    def test_local_ollama_needs_no_opt_in(self) -> None:
        provider = build_generator(GenerationSettings(provider="ollama", model="qwen2.5:3b"))
        assert provider is not None and not provider.is_remote

    def test_remote_ollama_needs_opt_in(self) -> None:
        with pytest.raises(ConfigurationError):
            build_generator(
                GenerationSettings(
                    provider="ollama", model="m", base_url="http://gpu-box.example:11434"
                )
            )

    def test_sibling_container_needs_opt_in_unless_listed(self) -> None:
        """A Compose service name is not known to be local until the operator says so."""
        unlisted = GenerationSettings(provider="ollama", model="m", base_url="http://ollama:11434")
        with pytest.raises(ConfigurationError, match="local_hosts"):
            build_generator(unlisted)
        listed = unlisted.model_copy(update={"local_hosts": ["Ollama"]})
        provider = build_generator(listed)
        assert provider is not None and not provider.is_remote

    def test_listed_hosts_do_not_make_other_hosts_local(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setenv("OPENAI_API_KEY", "sk-test")
        with pytest.raises(ConfigurationError, match="allow_remote"):
            build_generator(
                GenerationSettings(provider="openai", model="gpt", local_hosts=["ollama"])
            )

    def test_local_hosts_from_the_environment(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setenv("RAG_ENGINE_GENERATION__LOCAL_HOSTS", '["ollama", "llm.internal"]')
        assert load_settings(None).generation.local_hosts == ["ollama", "llm.internal"]

    @pytest.mark.parametrize("host", ["", "http://ollama", "ollama:11434", "two words"])
    def test_local_hosts_must_be_host_names(self, host: str) -> None:
        with pytest.raises(ValueError, match="local_hosts"):
            GenerationSettings(local_hosts=[host])

    def test_none(self) -> None:
        assert build_generator(GenerationSettings()) is None
