"""vLLM, llama.cpp and Gemini adapters against mocked HTTP transports."""

from __future__ import annotations

import json
from typing import Any

import httpx
import pytest

from rag_engine.config import GenerationSettings
from rag_engine.core.errors import ConfigurationError, GenerationError
from rag_engine.core.models import ChatMessage, GenerationOptions
from rag_engine.factory import build_generator
from rag_engine.generation.providers import GeminiProvider, LlamaCppProvider, VLLMProvider

MESSAGES = [
    ChatMessage(role="system", content="rules"),
    ChatMessage(role="user", content="hi"),
    ChatMessage(role="assistant", content="hello"),
    ChatMessage(role="user", content="cite"),
]
OPTIONS = GenerationOptions(temperature=0.2, max_tokens=64, stop=("END",))


def sse(*events: Any) -> str:
    return "".join(f"data: {json.dumps(e)}\n\n" for e in events)


class TestVLLM:
    def test_generate_and_streamed_usage(self) -> None:
        seen: list[dict[str, Any]] = []

        def handler(request: httpx.Request) -> httpx.Response:
            body = json.loads(request.content)
            seen.append(body)
            assert request.url.path == "/v1/chat/completions"
            if body["stream"]:
                return httpx.Response(
                    200,
                    text=sse(
                        {"choices": [{"delta": {"content": "Hi "}}]},
                        {"choices": [{"delta": {"content": "[1]"}, "finish_reason": "stop"}]},
                        {"choices": [], "usage": {"prompt_tokens": 9, "completion_tokens": 2}},
                    )
                    + "data: [DONE]\n\n",
                )
            return httpx.Response(
                200,
                json={
                    "model": "Qwen/Qwen2.5-7B-Instruct",
                    "choices": [{"message": {"content": "ok"}, "finish_reason": "stop"}],
                    "usage": {"prompt_tokens": 9, "completion_tokens": 1},
                },
            )

        provider = VLLMProvider(
            model="Qwen/Qwen2.5-7B-Instruct",
            base_url=VLLMProvider.DEFAULT_URL,
            transport=httpx.MockTransport(handler),
        )
        assert provider.provider == "vllm" and not provider.is_remote
        result = provider.generate(MESSAGES, OPTIONS)
        assert result.text == "ok" and result.usage.completion_tokens == 1
        assert seen[0]["max_tokens"] == 64 and "max_completion_tokens" not in seen[0]
        chunks = list(provider.stream(MESSAGES, OPTIONS))
        assert "".join(c.text for c in chunks) == "Hi [1]"
        assert seen[1]["stream_options"] == {"include_usage": True}
        assert chunks[-1].usage is not None and chunks[-1].usage.prompt_tokens == 9
        assert chunks[-1].finish_reason == "stop"

    @pytest.mark.parametrize(
        ("served", "ok", "message"),
        [
            (["m"], True, "vLLM serves 'm'"),
            (["other"], False, "does not serve 'm' (served: other)"),
            ([], False, "(served: none)"),
        ],
    )
    def test_health_compares_served_models(self, served: list[str], ok: bool, message: str) -> None:
        body = {"object": "list", "data": [{"id": name} for name in served]}
        provider = VLLMProvider(
            model="m",
            base_url="http://127.0.0.1:8001/v1",
            transport=httpx.MockTransport(lambda r: httpx.Response(200, json=body)),
        )
        healthy, text = provider.health()
        assert healthy is ok and message in text


class TestLlamaCpp:
    def test_compatible_payload_without_stream_options(self) -> None:
        seen: list[dict[str, Any]] = []

        def handler(request: httpx.Request) -> httpx.Response:
            seen.append(json.loads(request.content))
            return httpx.Response(
                200,
                text=sse(
                    {"choices": [{"delta": {"content": "A"}, "finish_reason": None}]},
                    {
                        "choices": [{"delta": {}, "finish_reason": "stop"}],
                        "usage": {"prompt_tokens": 4, "completion_tokens": 1},
                    },
                ),
            )

        provider = LlamaCppProvider(
            model="local",
            base_url=LlamaCppProvider.DEFAULT_URL,
            transport=httpx.MockTransport(handler),
        )
        chunks = list(provider.stream(MESSAGES, OPTIONS))
        assert "stream_options" not in seen[0] and seen[0]["max_tokens"] == 64
        assert chunks[-1].usage is not None and chunks[-1].usage.completion_tokens == 1

    @pytest.mark.parametrize(
        ("base_url", "expected"),
        [
            ("http://127.0.0.1:8080/v1", "http://127.0.0.1:8080/health"),
            ("http://127.0.0.1:8080/v1/", "http://127.0.0.1:8080/health"),
            ("http://gpu.local/llama/v1", "http://gpu.local/llama/health"),
            ("http://127.0.0.1:8080", "http://127.0.0.1:8080/health"),
        ],
    )
    def test_health_uses_the_root_endpoint(self, base_url: str, expected: str) -> None:
        urls: list[str] = []

        def handler(request: httpx.Request) -> httpx.Response:
            urls.append(str(request.url))
            return httpx.Response(200, json={"status": "ok"})

        provider = LlamaCppProvider(
            model="x", base_url=base_url, transport=httpx.MockTransport(handler)
        )
        assert provider.health()[0] is True
        assert urls == [expected]

    def test_health_reports_loading(self) -> None:
        provider = LlamaCppProvider(
            model="x",
            base_url="http://127.0.0.1:8080/v1",
            transport=httpx.MockTransport(
                lambda r: httpx.Response(503, json={"error": {"message": "Loading model"}})
            ),
        )
        assert provider.health() == (False, "llama.cpp server is loading the model")


GEMINI_REPLY = {
    "candidates": [
        {
            "content": {
                "role": "model",
                "parts": [{"text": "thinking...", "thought": True}, {"text": "Reset [1]."}],
            },
            "finishReason": "STOP",
        }
    ],
    "usageMetadata": {"promptTokenCount": 12, "candidatesTokenCount": 4},
    "modelVersion": "gemini-2.5-flash",
}


def gemini(handler: Any, model: str = "gemini-2.5-flash") -> GeminiProvider:
    return GeminiProvider(
        model=model,
        base_url=GeminiProvider.DEFAULT_URL,
        headers={"x-goog-api-key": "k"},
        transport=httpx.MockTransport(handler),
        max_retries=0,
    )


class TestGemini:
    def test_generate_payload_and_reply(self) -> None:
        seen: dict[str, Any] = {}

        def handler(request: httpx.Request) -> httpx.Response:
            seen["path"] = request.url.path
            seen["query"] = str(request.url.query, "ascii") if request.url.query else ""
            seen["key"] = request.headers.get("x-goog-api-key")
            seen["body"] = json.loads(request.content)
            return httpx.Response(200, json=GEMINI_REPLY)

        provider = gemini(handler, model="models/gemini-2.5-flash")
        result = provider.generate(MESSAGES, OPTIONS.model_copy(update={"response_format": "json"}))
        assert seen["path"] == "/v1beta/models/gemini-2.5-flash:generateContent"
        assert seen["query"] == "" and seen["key"] == "k"
        assert seen["body"] == {
            "contents": [
                {"role": "user", "parts": [{"text": "hi"}]},
                {"role": "model", "parts": [{"text": "hello"}]},
                {"role": "user", "parts": [{"text": "cite"}]},
            ],
            "generationConfig": {
                "temperature": 0.2,
                "maxOutputTokens": 64,
                "stopSequences": ["END"],
                "responseMimeType": "application/json",
            },
            "systemInstruction": {"parts": [{"text": "rules"}]},
        }
        assert result.text == "Reset [1]."
        assert (result.usage.prompt_tokens, result.usage.completion_tokens) == (12, 4)
        assert result.finish_reason == "STOP" and result.model == "gemini-2.5-flash"
        assert provider.is_remote

    def test_stream(self) -> None:
        def handler(request: httpx.Request) -> httpx.Response:
            assert request.url.path.endswith(":streamGenerateContent")
            assert request.url.params["alt"] == "sse"
            return httpx.Response(
                200,
                text=sse(
                    {"candidates": [{"content": {"parts": [{"text": "Re"}]}}]},
                    {"candidates": [{"content": {"parts": [{"text": "set [1]."}]}}]},
                    {
                        "candidates": [{"content": {"parts": []}, "finishReason": "STOP"}],
                        "usageMetadata": {"promptTokenCount": 3, "candidatesTokenCount": 2},
                    },
                ),
            )

        chunks = list(gemini(handler).stream(MESSAGES, OPTIONS))
        assert "".join(c.text for c in chunks) == "Reset [1]."
        last = chunks[-1]
        assert last.done and last.finish_reason == "STOP"
        assert last.usage is not None and last.usage.completion_tokens == 2

    def test_blocked_prompt_is_an_error(self) -> None:
        reply = {"promptFeedback": {"blockReason": "SAFETY"}}
        with pytest.raises(GenerationError, match=r"blocked \(SAFETY\)") as caught:
            gemini(lambda r: httpx.Response(200, json=reply)).generate(MESSAGES, OPTIONS)
        assert caught.value.kind == "bad_request"

    def test_safety_stop_returns_empty_text(self) -> None:
        reply = {"candidates": [{"finishReason": "SAFETY"}]}
        result = gemini(lambda r: httpx.Response(200, json=reply)).generate(MESSAGES, OPTIONS)
        assert result.text == "" and result.finish_reason == "SAFETY"

    def test_http_errors_are_normalized(self) -> None:
        body = {
            "error": {"code": 400, "message": "API key not valid", "status": "INVALID_ARGUMENT"}
        }
        with pytest.raises(GenerationError, match="API key not valid") as caught:
            gemini(lambda r: httpx.Response(400, json=body)).generate(MESSAGES, OPTIONS)
        assert caught.value.kind == "bad_request" and caught.value.status_code == 400

    def test_stream_error_event(self) -> None:
        text = sse({"error": {"message": "quota exceeded"}})
        provider = gemini(lambda r: httpx.Response(200, text=text))
        with pytest.raises(GenerationError, match="quota exceeded"):
            list(provider.stream(MESSAGES, OPTIONS))

    def test_health(self) -> None:
        paths: list[str] = []

        def handler(request: httpx.Request) -> httpx.Response:
            paths.append(request.url.path)
            return httpx.Response(200, json={"name": "models/gemini-2.5-flash"})

        assert gemini(handler).health()[0] is True
        assert paths == ["/v1beta/models/gemini-2.5-flash"]
        missing = gemini(lambda r: httpx.Response(404, json={"error": {"message": "not found"}}))
        assert missing.health()[0] is False


class TestFactory:
    def test_local_servers_need_no_key_and_no_allow_remote(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setenv("MY_VLLM_KEY", "secret")
        vllm = build_generator(
            GenerationSettings(provider="vllm", model="m", api_key_env="MY_VLLM_KEY")
        )
        assert isinstance(vllm, VLLMProvider)
        assert vllm.base_url == "http://127.0.0.1:8000/v1"
        assert vllm._client.headers["Authorization"] == "Bearer secret"
        llama = build_generator(GenerationSettings(provider="llamacpp", model="local"))
        assert isinstance(llama, LlamaCppProvider)
        assert llama.base_url == "http://127.0.0.1:8080/v1"
        assert "Authorization" not in llama._client.headers

    def test_remote_vllm_needs_allow_remote(self) -> None:
        cfg = GenerationSettings(provider="vllm", model="m", base_url="http://gpu.example.com/v1")
        with pytest.raises(ConfigurationError, match="allow_remote"):
            build_generator(cfg)
        assert build_generator(cfg.model_copy(update={"allow_remote": True})) is not None

    def test_gemini_needs_a_key_and_allow_remote(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.delenv("GEMINI_API_KEY", raising=False)
        with pytest.raises(ConfigurationError, match="GEMINI_API_KEY"):
            build_generator(GenerationSettings(provider="gemini", model="gemini-2.5-flash"))
        monkeypatch.setenv("GEMINI_API_KEY", "g-key")
        with pytest.raises(ConfigurationError, match="allow_remote"):
            build_generator(GenerationSettings(provider="gemini", model="gemini-2.5-flash"))
        provider = build_generator(
            GenerationSettings(provider="gemini", model="gemini-2.5-flash", allow_remote=True)
        )
        assert isinstance(provider, GeminiProvider)
        assert provider._client.headers["x-goog-api-key"] == "g-key"
        assert "g-key" not in provider.base_url
