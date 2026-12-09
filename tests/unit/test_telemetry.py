"""OpenTelemetry export: spans, metrics, privacy and configuration."""

from __future__ import annotations

import subprocess
import sys
from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from opentelemetry.sdk.metrics import MeterProvider
from opentelemetry.sdk.metrics.export import InMemoryMetricReader
from opentelemetry.sdk.trace import ReadableSpan, TracerProvider
from opentelemetry.sdk.trace.export import SimpleSpanProcessor
from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter
from opentelemetry.trace import SpanKind, StatusCode

from helpers import FakeGenerator, make_engine, make_settings
from rag_engine import RAGEngine
from rag_engine.api.app import create_app
from rag_engine.config import TelemetrySettings
from rag_engine.core.errors import ConfigurationError, DependencyMissingError, GenerationError
from rag_engine.observability.telemetry import NOOP, OpenTelemetry, build_telemetry

SECRET_QUERY = "zebra passphrase rotation"
SECRET_TEXT = b"The zebra passphrase rotation happens every ninety days. Keys live in the vault."


@dataclass
class Otel:
    telemetry: OpenTelemetry
    spans: InMemorySpanExporter
    metrics: InMemoryMetricReader

    def finished(self) -> list[ReadableSpan]:
        return list(self.spans.get_finished_spans())

    def named(self, name: str) -> ReadableSpan:
        matches = [s for s in self.finished() if s.name == name]
        assert len(matches) == 1, [s.name for s in self.finished()]
        return matches[0]

    def points(self, metric: str) -> list[Any]:
        data = self.metrics.get_metrics_data()
        found = []
        for rm in data.resource_metrics if data else ():
            for sm in rm.scope_metrics:
                for m in sm.metrics:
                    if m.name == metric:
                        found.extend(m.data.data_points)
        return found


@pytest.fixture
def otel() -> Iterator[Otel]:
    spans = InMemorySpanExporter()
    tracer_provider = TracerProvider()
    tracer_provider.add_span_processor(SimpleSpanProcessor(spans))
    reader = InMemoryMetricReader()
    meter_provider = MeterProvider(metric_readers=[reader])
    telemetry = OpenTelemetry(
        tracer_provider, meter_provider, owned=[tracer_provider, meter_provider]
    )
    yield Otel(telemetry, spans, reader)
    telemetry.shutdown()


@pytest.fixture
def rag(tmp_path: Path, otel: Otel) -> Iterator[RAGEngine]:
    with make_engine(tmp_path, generator=FakeGenerator(), telemetry=otel.telemetry) as engine:
        engine.create_collection("docs")
        engine.ingest_bytes("docs", SECRET_TEXT, "secret-plan.txt")
        otel.spans.clear()
        yield engine


def assert_no_content(spans: list[ReadableSpan]) -> None:
    """No span name or attribute quotes the query, the document text or the file name."""
    for span in spans:
        values = [span.name, *(str(v) for v in (span.attributes or {}).values())]
        for value in values:
            for secret in ("zebra", "passphrase", "secret-plan", "vault"):
                assert secret not in value.lower(), (span.name, value)


def test_retrieve_spans_nest_stages(rag: RAGEngine, otel: Otel) -> None:
    rag.retrieve(SECRET_QUERY, "docs", mode="hybrid", top_k=3, graph=False)
    root = otel.named("rag.retrieve")
    assert root.attributes == {
        "rag.collection": "docs",
        "rag.retrieval.mode": "hybrid",
        "rag.retrieval.top_k": 3,
        "rag.retrieval.hits": 1,
        "rag.retrieval.warnings": 0,
    }
    stages = {s.name: s for s in otel.finished() if s.name.startswith("rag.retrieve.")}
    assert set(stages) == {
        "rag.retrieve.query_processing",
        "rag.retrieve.sparse",
        "rag.retrieve.dense",
        "rag.retrieve.fusion",
    }
    for stage in stages.values():
        assert stage.parent is not None and stage.parent.span_id == root.context.span_id
    assert stages["rag.retrieve.dense"].attributes == {"rag.candidates": 1}
    assert_no_content(otel.finished())
    (point,) = otel.points("rag.retrieval.duration")
    assert point.attributes == {"rag.collection": "docs", "rag.retrieval.mode": "hybrid"}
    assert point.count == 1


def test_query_spans_and_generation_metrics(rag: RAGEngine, otel: Otel) -> None:
    answer = rag.query(SECRET_QUERY, "docs")
    query = otel.named("rag.query")
    chat = otel.named("chat fake-model")
    retrieve = otel.named("rag.retrieve")
    assert chat.kind is SpanKind.CLIENT
    assert chat.parent is not None and chat.parent.span_id == query.context.span_id
    assert retrieve.parent is not None and retrieve.parent.span_id == query.context.span_id
    assert chat.attributes == {
        "gen_ai.operation.name": "chat",
        "gen_ai.provider.name": "fake",
        "gen_ai.request.model": "fake-model",
        "gen_ai.usage.input_tokens": 10,
        "gen_ai.usage.output_tokens": 5,
    }
    assert query.attributes is not None
    assert query.attributes["rag.answer.status"] == answer.status.value
    assert query.attributes["rag.context.items"] == 1
    assert query.attributes["rag.stream"] is False
    assert_no_content(otel.finished())
    tokens = {
        p.attributes["gen_ai.token.type"]: p.sum for p in otel.points("gen_ai.client.token.usage")
    }
    assert tokens == {"input": 10, "output": 5}
    (duration,) = otel.points("gen_ai.client.operation.duration")
    assert "error.type" not in duration.attributes


def test_generation_failure_marks_spans(tmp_path: Path, otel: Otel) -> None:
    class Broken(FakeGenerator):
        def generate(self, messages: Any, options: Any) -> Any:
            raise GenerationError("fake", "server", "upstream said: zebra passphrase")

    with make_engine(tmp_path, generator=Broken(), telemetry=otel.telemetry) as engine:
        engine.create_collection("docs")
        engine.ingest_bytes("docs", SECRET_TEXT, "a.txt")
        with pytest.raises(GenerationError):
            engine.query(SECRET_QUERY, "docs")
    for name in ("chat fake-model", "rag.query"):
        span = otel.named(name)
        assert span.status.status_code is StatusCode.ERROR
        assert span.status.description == "generation_error"
        assert span.attributes is not None and span.attributes["error.type"] == "generation_error"
        assert not span.events  # no recorded exception, so no message
    assert_no_content(otel.finished())
    (duration,) = otel.points("gen_ai.client.operation.duration")
    assert duration.attributes["error.type"] == "generation_error"


def test_stream_query_spans(rag: RAGEngine, otel: Otel) -> None:
    events = list(rag.stream_query(SECRET_QUERY, "docs"))
    assert events[-1].type == "answer"
    query = otel.named("rag.query")
    chat = otel.named("chat fake-model")
    assert query.attributes is not None and query.attributes["rag.stream"] is True
    assert chat.parent is not None and chat.parent.span_id == query.context.span_id
    assert otel.named("rag.retrieve").parent.span_id == query.context.span_id  # type: ignore[union-attr]
    assert chat.attributes is not None and chat.attributes["gen_ai.usage.output_tokens"] == 5


def test_stream_cancelled_by_client(rag: RAGEngine, otel: Otel) -> None:
    stream = rag.stream_query(SECRET_QUERY, "docs")
    for event in stream:
        if event.type == "delta":
            break
    stream.close()
    for name in ("rag.query", "chat fake-model"):
        span = otel.named(name)
        assert span.status.status_code is not StatusCode.ERROR
        assert span.attributes is not None and span.attributes["rag.cancelled"] is True


def test_ingest_span_and_counters(tmp_path: Path, otel: Otel) -> None:
    with make_engine(tmp_path, telemetry=otel.telemetry) as engine:
        engine.create_collection("docs")
        engine.ingest_bytes("docs", SECRET_TEXT, "secret-plan.txt")
        engine.ingest_bytes("docs", SECRET_TEXT, "secret-plan.txt")
    spans = [s for s in otel.finished() if s.name == "rag.ingest"]
    assert [s.attributes["rag.ingest.indexed"] for s in spans] == [1, 0]  # type: ignore[index]
    assert spans[1].attributes["rag.ingest.unchanged"] == 1  # type: ignore[index]
    assert spans[0].attributes["rag.ingest.chunks"] == 1  # type: ignore[index]
    assert_no_content(otel.finished())
    docs = {p.attributes["rag.status"]: p.value for p in otel.points("rag.ingestion.documents")}
    assert docs == {"indexed": 1, "unchanged": 1}
    (chunks,) = otel.points("rag.ingestion.chunks")
    assert chunks.value == 1


def test_api_server_span_continues_the_callers_trace(tmp_path: Path, otel: Otel) -> None:
    settings = make_settings(tmp_path)
    with make_engine(tmp_path, telemetry=otel.telemetry) as engine:
        engine.create_collection("docs")
        engine.ingest_bytes("docs", SECRET_TEXT, "a.txt")
        otel.spans.clear()
        with TestClient(create_app(settings, engine=engine)) as client:
            trace_id = "4bf92f3577b34da6a3ce929d0e0e4736"
            response = client.post(
                "/api/v1/retrieval",
                json={"query": SECRET_QUERY, "collection": "docs"},
                headers={"traceparent": f"00-{trace_id}-00f067aa0ba902b7-01"},
            )
            assert response.status_code == 200
            assert client.get("/api/v1/collections/missing").status_code == 404
    server = otel.named("POST /api/v1/retrieval")
    assert server.kind is SpanKind.SERVER
    assert format(server.context.trace_id, "032x") == trace_id
    assert server.attributes is not None
    assert server.attributes["http.route"] == "/api/v1/retrieval"
    assert server.attributes["http.response.status_code"] == 200
    assert server.attributes["rag.request_id"] == response.headers["x-request-id"]
    retrieve = otel.named("rag.retrieve")
    assert retrieve.parent is not None and retrieve.parent.span_id == server.context.span_id
    missing = otel.named("GET /api/v1/collections/{name}")
    assert missing.status.status_code is not StatusCode.ERROR  # 4xx is not a server error
    assert_no_content(otel.finished())
    routes = {
        (p.attributes["http.route"], p.attributes["http.response.status_code"])
        for p in otel.points("http.server.request.duration")
    }
    assert routes == {
        ("/api/v1/retrieval", 200),
        ("/api/v1/collections/{name}", 404),
    }


def test_disabled_is_noop() -> None:
    assert build_telemetry(TelemetrySettings()) is NOOP
    assert build_telemetry(TelemetrySettings(enabled=True, traces=False, metrics=False)) is NOOP


def test_noop_engine_does_not_import_opentelemetry(tmp_path: Path) -> None:
    script = (
        "import sys\n"
        "from rag_engine import RAGEngine\n"
        "from helpers import make_settings\n"
        "import pathlib\n"
        f"s = make_settings(pathlib.Path({str(tmp_path)!r}))\n"
        "with RAGEngine.from_settings(s) as e:\n"
        "    e.create_collection('docs')\n"
        "    e.retrieve('x', 'docs')\n"
        "print(any(m.startswith('opentelemetry') for m in sys.modules))\n"
    )
    tests_dir = Path(__file__).resolve().parents[1]
    out = subprocess.run(  # noqa: S603 - our own interpreter and script
        [sys.executable, "-c", script], cwd=tests_dir, capture_output=True, text=True, check=True
    )
    assert out.stdout.strip() == "False"


def test_remote_endpoint_needs_allow_remote() -> None:
    with pytest.raises(ConfigurationError, match="allow_remote"):
        build_telemetry(TelemetrySettings(enabled=True, endpoint="https://otel.example.com"))
    local = build_telemetry(
        TelemetrySettings(enabled=True, endpoint="http://collector:4318", local_hosts=["collector"])
    )
    local.shutdown()
    remote = build_telemetry(
        TelemetrySettings(enabled=True, endpoint="https://otel.example.com", allow_remote=True)
    )
    remote.shutdown()


def test_headers_from_environment(monkeypatch: pytest.MonkeyPatch) -> None:
    from rag_engine.observability.telemetry import _headers

    monkeypatch.setenv("OTEL_AUTH", "Authorization=Bearer abc, x-tenant = t1")
    assert _headers("OTEL_AUTH") == {"authorization": "Bearer abc", "x-tenant": "t1"}
    monkeypatch.setenv("OTEL_AUTH", "nonsense")
    with pytest.raises(ConfigurationError, match="key=value"):
        _headers("OTEL_AUTH")


def test_global_exporter_uses_host_providers(monkeypatch: pytest.MonkeyPatch, otel: Otel) -> None:
    from opentelemetry import metrics, trace

    provider = TracerProvider()
    provider.add_span_processor(SimpleSpanProcessor(otel.spans))
    monkeypatch.setattr(trace, "get_tracer_provider", lambda: provider)
    monkeypatch.setattr(metrics, "get_meter_provider", MeterProvider)
    telemetry = build_telemetry(TelemetrySettings(enabled=True, exporter="global"))
    with telemetry.span("rag.retrieve"):
        pass
    telemetry.shutdown()  # leaves host providers running
    assert [s.name for s in otel.finished()] == ["rag.retrieve"]
    with provider.get_tracer("t").start_as_current_span("still-works"):
        pass
    assert otel.finished()[-1].name == "still-works"


def test_missing_sdk_names_the_extra(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setitem(sys.modules, "opentelemetry.sdk.trace", None)
    with pytest.raises(DependencyMissingError, match=r"rag-engine\[otel\]"):
        build_telemetry(TelemetrySettings(enabled=True))


def test_engine_from_settings_builds_and_shuts_down(tmp_path: Path) -> None:
    settings = make_settings(tmp_path, telemetry={"enabled": True, "metric_interval_s": 3600})
    with RAGEngine.from_settings(settings) as engine:
        assert isinstance(engine.telemetry, OpenTelemetry)
        telemetry = engine.telemetry
    assert telemetry._owned == []  # shut down on close


def test_failed_reranker_marks_only_its_stage(tmp_path: Path, otel: Otel) -> None:
    from rag_engine.core.errors import RerankerError

    class Broken:
        model = "broken"
        score_kind = "cross_encoder_score"

        def score(self, query: str, texts: list[str]) -> list[float]:
            raise RerankerError("fake", "zebra passphrase in the error")

    with make_engine(tmp_path, telemetry=otel.telemetry) as engine:
        engine.reranker = Broken()  # type: ignore[assignment]
        engine._build_query_components()
        engine.create_collection("docs")
        engine.ingest_bytes("docs", SECRET_TEXT, "a.txt")
        result = engine.retrieve(SECRET_QUERY, "docs", rerank=True)
    assert result.hits and result.trace.warnings
    stage = otel.named("rag.retrieve.rerank")
    assert stage.status.status_code is StatusCode.ERROR
    assert stage.attributes is not None and stage.attributes["error.type"] == "reranker_error"
    root = otel.named("rag.retrieve")
    assert root.status.status_code is not StatusCode.ERROR
    assert root.attributes is not None and root.attributes["rag.retrieval.warnings"] == 1
    assert_no_content(otel.finished())


@pytest.mark.parametrize(
    ("telemetry", "status", "detail"),
    [
        ({}, "info", "disabled"),
        ({"enabled": True}, "ok", "traces, metrics over OTLP/HTTP to http://127.0.0.1:4318"),
        ({"enabled": True, "metrics": False, "exporter": "global"}, "ok", "traces to the host"),
        ({"enabled": True, "endpoint": "https://otel.example.com"}, "fail", "allow_remote"),
    ],
)
def test_doctor_reports_telemetry(
    tmp_path: Path, telemetry: dict[str, Any], status: str, detail: str
) -> None:
    from rag_engine.cli.doctor import _telemetry_check

    check = _telemetry_check(make_settings(tmp_path, telemetry=telemetry))
    assert check.status == status and detail in check.detail
