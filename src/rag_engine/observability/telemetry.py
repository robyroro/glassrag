"""Opt-in OpenTelemetry traces and metrics (settings section ``[telemetry]``).

:data:`NOOP` is used unless telemetry is enabled; it imports nothing from OpenTelemetry. Spans and
metrics carry names, counts, timings, statuses and error codes only: query text, document text,
answers, file names, metadata values and exception messages are never recorded.
"""

from __future__ import annotations

import logging
import os
from collections.abc import Iterator, Mapping, Sequence
from contextlib import contextmanager
from typing import TYPE_CHECKING, Any, Literal

from rag_engine import __version__
from rag_engine.config import TelemetrySettings, is_local_url
from rag_engine.core.errors import ConfigurationError, DependencyMissingError

if TYPE_CHECKING:
    from opentelemetry.metrics import MeterProvider
    from opentelemetry.trace import TracerProvider

    from rag_engine.core.models import TokenUsage

logger = logging.getLogger(__name__)

AttributeValue = str | bool | int | float | Sequence[str]
Attributes = Mapping[str, AttributeValue]
SpanKind = Literal["internal", "server", "client"]

_SECONDS_BUCKETS = (0.005, 0.01, 0.025, 0.05, 0.075, 0.1, 0.25, 0.5, 0.75, 1, 2.5, 5, 7.5, 10)
_GENAI_SECONDS_BUCKETS = (0.01, 0.02, 0.04, 0.08, 0.16, 0.32, 0.64, 1.28, 2.56, 5.12, 10.24, 20.48,
                          40.96, 81.92)  # fmt: skip
_TOKEN_BUCKETS = (1, 4, 16, 64, 256, 1024, 4096, 16384, 65536, 262144, 1048576)


def error_type(exc: BaseException) -> str:
    """The rag-engine error code, or the exception class name; never the message."""
    code = getattr(exc, "code", None)
    return code if isinstance(code, str) and code else type(exc).__name__


class Span:
    """A span handle. This base class is the no-op used when tracing is off."""

    def set(self, key: str, value: AttributeValue) -> None:
        """Set one attribute."""

    def set_many(self, attributes: Attributes) -> None:
        for key, value in attributes.items():
            self.set(key, value)

    def rename(self, name: str) -> None:
        """Change the span name (e.g. once the HTTP route is known)."""

    def set_error(self, kind: str) -> None:
        """Mark the span failed with an error code; no message is recorded."""

    def fail(self, exc: BaseException) -> None:
        self.set_error(error_type(exc))

    def end(self) -> None:
        """End the span."""

    @contextmanager
    def activate(self) -> Iterator[None]:
        """Make this span current for a synchronous block, so spans started inside nest under it."""
        yield


_NOOP_SPAN = Span()


class Telemetry:
    """Tracing and metrics facade. This base class records nothing; see :class:`OpenTelemetry`."""

    enabled = False

    def start(
        self,
        name: str,
        attributes: Attributes | None = None,
        *,
        kind: SpanKind = "internal",
        parent: Span | None = None,
        carrier: Mapping[str, str] | None = None,
    ) -> Span:
        """Start a span without making it current.

        ``parent`` makes it an explicit child; ``carrier`` (HTTP headers) continues a remote
        trace from ``traceparent``. Otherwise the current span, if any, is the parent.
        """
        return _NOOP_SPAN

    @contextmanager
    def span(
        self, name: str, attributes: Attributes | None = None, *, kind: SpanKind = "internal"
    ) -> Iterator[Span]:
        """A current span around a synchronous block; an exception marks it failed."""
        span = self.start(name, attributes, kind=kind)
        try:
            with span.activate():
                yield span
        except BaseException as exc:
            span.fail(exc)
            raise
        finally:
            span.end()

    def record_request(self, method: str, route: str, status: int, seconds: float) -> None:
        """One HTTP request handled."""

    def record_retrieval(self, collection: str, mode: str, seconds: float) -> None:
        """One retrieval completed."""

    def record_generation(
        self,
        provider: str,
        model: str,
        seconds: float,
        usage: TokenUsage | None = None,
        error: str | None = None,
    ) -> None:
        """One generation call finished (``error`` is the error code when it failed)."""

    def record_ingestion(self, collection: str, statuses: Mapping[str, int], chunks: int) -> None:
        """Documents ingested in one batch, by status, and the chunks they produced."""

    def shutdown(self) -> None:
        """Flush and stop the exporters this instance created."""


NOOP = Telemetry()


class _OTelSpan(Span):
    def __init__(self, span: Any) -> None:
        self.span = span

    def set(self, key: str, value: AttributeValue) -> None:
        self.span.set_attribute(key, value)

    def rename(self, name: str) -> None:
        self.span.update_name(name)

    def set_error(self, kind: str) -> None:
        from opentelemetry.trace import Status, StatusCode

        self.span.set_attribute("error.type", kind)
        self.span.set_status(Status(StatusCode.ERROR, kind))

    def end(self) -> None:
        self.span.end()

    @contextmanager
    def activate(self) -> Iterator[None]:
        from opentelemetry import trace

        with trace.use_span(
            self.span, end_on_exit=False, record_exception=False, set_status_on_exception=False
        ):
            yield


class OpenTelemetry(Telemetry):
    """Telemetry backed by OpenTelemetry tracer and meter providers.

    Providers listed in ``owned`` are shut down by :meth:`shutdown`; providers configured by the
    host application are left alone.
    """

    enabled = True

    def __init__(
        self,
        tracer_provider: TracerProvider | None,
        meter_provider: MeterProvider | None,
        *,
        owned: Sequence[Any] = (),
    ) -> None:
        from opentelemetry import trace

        self._trace = trace
        self._owned = list(owned)
        self._tracer = (
            tracer_provider.get_tracer("rag_engine", __version__) if tracer_provider else None
        )
        self._kinds = {
            "internal": trace.SpanKind.INTERNAL,
            "server": trace.SpanKind.SERVER,
            "client": trace.SpanKind.CLIENT,
        }
        self._meter = (
            meter_provider.get_meter("rag_engine", __version__) if meter_provider else None
        )
        if self._meter is not None:
            meter = self._meter
            self._http = meter.create_histogram(
                "http.server.request.duration",
                unit="s",
                description="Duration of HTTP server requests.",
                explicit_bucket_boundaries_advisory=_SECONDS_BUCKETS,
            )
            self._retrieval = meter.create_histogram(
                "rag.retrieval.duration",
                unit="s",
                description="Duration of retrievals, all stages included.",
                explicit_bucket_boundaries_advisory=_SECONDS_BUCKETS,
            )
            self._genai_duration = meter.create_histogram(
                "gen_ai.client.operation.duration",
                unit="s",
                description="Duration of generation calls.",
                explicit_bucket_boundaries_advisory=_GENAI_SECONDS_BUCKETS,
            )
            self._genai_tokens = meter.create_histogram(
                "gen_ai.client.token.usage",
                unit="{token}",
                description="Tokens used per generation call.",
                explicit_bucket_boundaries_advisory=_TOKEN_BUCKETS,
            )
            self._documents = meter.create_counter(
                "rag.ingestion.documents",
                unit="{document}",
                description="Documents processed by ingestion, by status.",
            )
            self._chunks = meter.create_counter(
                "rag.ingestion.chunks", unit="{chunk}", description="Chunks written by ingestion."
            )

    def start(
        self,
        name: str,
        attributes: Attributes | None = None,
        *,
        kind: SpanKind = "internal",
        parent: Span | None = None,
        carrier: Mapping[str, str] | None = None,
    ) -> Span:
        if self._tracer is None:
            return _NOOP_SPAN
        context = None
        if isinstance(parent, _OTelSpan):
            context = self._trace.set_span_in_context(parent.span)
        elif carrier is not None:
            from opentelemetry import propagate

            context = propagate.extract(carrier)
        span = self._tracer.start_span(
            name, context=context, kind=self._kinds[kind], attributes=dict(attributes or {})
        )
        return _OTelSpan(span)

    def record_request(self, method: str, route: str, status: int, seconds: float) -> None:
        if self._meter is not None:
            self._http.record(
                seconds,
                {
                    "http.request.method": method,
                    "http.route": route,
                    "http.response.status_code": status,
                },
            )

    def record_retrieval(self, collection: str, mode: str, seconds: float) -> None:
        if self._meter is not None:
            self._retrieval.record(
                seconds, {"rag.collection": collection, "rag.retrieval.mode": mode}
            )

    def record_generation(
        self,
        provider: str,
        model: str,
        seconds: float,
        usage: TokenUsage | None = None,
        error: str | None = None,
    ) -> None:
        if self._meter is None:
            return
        attributes: dict[str, AttributeValue] = {
            "gen_ai.operation.name": "chat",
            "gen_ai.provider.name": provider,
            "gen_ai.request.model": model,
        }
        if error is not None:
            attributes["error.type"] = error
        self._genai_duration.record(seconds, attributes)
        if usage is not None:
            for kind, count in (
                ("input", usage.prompt_tokens),
                ("output", usage.completion_tokens),
            ):
                if count is not None:
                    self._genai_tokens.record(count, {**attributes, "gen_ai.token.type": kind})

    def record_ingestion(self, collection: str, statuses: Mapping[str, int], chunks: int) -> None:
        if self._meter is None:
            return
        for status, count in statuses.items():
            if count:
                self._documents.add(count, {"rag.collection": collection, "rag.status": status})
        if chunks:
            self._chunks.add(chunks, {"rag.collection": collection})

    def shutdown(self) -> None:
        for provider in self._owned:
            try:
                provider.shutdown()
            except Exception:  # an unreachable collector must not break shutdown
                logger.warning("telemetry exporter did not shut down cleanly", exc_info=True)
        self._owned.clear()


def _headers(env_name: str | None) -> dict[str, str]:
    if not env_name:
        return {}
    raw = os.environ.get(env_name, "")
    headers: dict[str, str] = {}
    for part in raw.split(","):
        if not part.strip():
            continue
        key, sep, value = part.partition("=")
        if not sep or not key.strip():
            raise ConfigurationError(
                f"telemetry headers in {env_name} must look like 'key=value,key=value'"
            )
        headers[key.strip().lower()] = value.strip()
    return headers


def build_telemetry(cfg: TelemetrySettings) -> Telemetry:
    """Telemetry for the settings: :data:`NOOP` when disabled."""
    if not cfg.enabled or not (cfg.traces or cfg.metrics):
        return NOOP
    if cfg.exporter == "global":
        try:
            from opentelemetry import metrics, trace
        except ImportError as exc:
            raise DependencyMissingError("opentelemetry-api", "otel") from exc
        return OpenTelemetry(
            trace.get_tracer_provider() if cfg.traces else None,
            metrics.get_meter_provider() if cfg.metrics else None,
        )

    if not is_local_url(cfg.endpoint, cfg.local_hosts):
        if not cfg.allow_remote:
            raise ConfigurationError(
                f"telemetry endpoint {cfg.endpoint} is not on this machine. Set "
                "telemetry.allow_remote = true to allow it, or list the host in "
                "telemetry.local_hosts if it runs on this machine (e.g. a Compose service)."
            )
        logger.warning("telemetry exports traces and metrics to %s", cfg.endpoint)
    try:
        from opentelemetry.exporter.otlp.proto.http.metric_exporter import OTLPMetricExporter
        from opentelemetry.exporter.otlp.proto.http.trace_exporter import OTLPSpanExporter
        from opentelemetry.sdk.metrics import MeterProvider as SdkMeterProvider
        from opentelemetry.sdk.metrics.export import PeriodicExportingMetricReader
        from opentelemetry.sdk.resources import Resource
        from opentelemetry.sdk.trace import TracerProvider as SdkTracerProvider
        from opentelemetry.sdk.trace.export import BatchSpanProcessor
        from opentelemetry.sdk.trace.sampling import ParentBased, TraceIdRatioBased
    except ImportError as exc:
        raise DependencyMissingError("opentelemetry-sdk", "otel") from exc

    headers = _headers(cfg.headers_env)
    resource = Resource.create(
        {
            **cfg.resource_attributes,
            "service.name": cfg.service_name,
            "service.version": __version__,
        }
    )
    tracer_provider = meter_provider = None
    if cfg.traces:
        tracer_provider = SdkTracerProvider(
            resource=resource, sampler=ParentBased(TraceIdRatioBased(cfg.sample_ratio))
        )
        tracer_provider.add_span_processor(
            BatchSpanProcessor(
                OTLPSpanExporter(
                    endpoint=f"{cfg.endpoint}/v1/traces", headers=headers, timeout=cfg.timeout_s
                )
            )
        )
    if cfg.metrics:
        reader = PeriodicExportingMetricReader(
            OTLPMetricExporter(
                endpoint=f"{cfg.endpoint}/v1/metrics", headers=headers, timeout=cfg.timeout_s
            ),
            export_interval_millis=cfg.metric_interval_s * 1000,
        )
        meter_provider = SdkMeterProvider(resource=resource, metric_readers=[reader])
    logger.info("telemetry: exporting over OTLP/HTTP to %s", cfg.endpoint)
    owned = [p for p in (tracer_provider, meter_provider) if p is not None]
    return OpenTelemetry(tracer_provider, meter_provider, owned=owned)


__all__ = ["NOOP", "OpenTelemetry", "Span", "Telemetry", "build_telemetry", "error_type"]
