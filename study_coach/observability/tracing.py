"""OpenTelemetry Distributed Tracing for Study Coach Agent.

Links every request from initial learner query through planning, tool execution,
and response synthesis via W3C TraceContext spans (`agent.session`, `agent.think`, `agent.tool`).
Supports Google Cloud Trace in cloud environments and OTLP/in-memory/console exporters locally.
"""

from __future__ import annotations

import time
from collections.abc import Iterator
from contextlib import contextmanager
from typing import Any

from opentelemetry import trace
from opentelemetry.sdk.resources import Resource
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import (
    BatchSpanProcessor,
    ConsoleSpanExporter,
    SimpleSpanProcessor,
    SpanExporter,
)
from opentelemetry.sdk.trace.sampling import TraceIdRatioBased
from opentelemetry.trace import Status, StatusCode

from study_coach.config.settings import Settings, get_settings

_TRACING_INITIALIZED = False


def configure_tracing(
    settings: Settings | None = None,
    custom_exporter: SpanExporter | None = None,
) -> TracerProvider:
    """Initialize OpenTelemetry TracerProvider with Cloud Trace, OTLP, or custom/console exporter."""
    global _TRACING_INITIALIZED
    cfg = settings or get_settings()

    existing = trace.get_tracer_provider()
    if isinstance(existing, TracerProvider):
        if custom_exporter is not None:
            existing.add_span_processor(SimpleSpanProcessor(custom_exporter))
        _TRACING_INITIALIZED = True
        return existing

    if _TRACING_INITIALIZED and custom_exporter is None and isinstance(existing, TracerProvider):
        return existing

    resource = Resource.create(
        {
            "service.name": cfg.app_name,
            "deployment.environment": cfg.app_env,
        }
    )
    # In local/dev or tests sample 100%; in prod use configured dynamic sampling ratio
    sample_rate = 1.0 if (cfg.app_env == "local" or custom_exporter is not None) else cfg.trace_sample_rate
    provider = TracerProvider(resource=resource, sampler=TraceIdRatioBased(sample_rate))

    if custom_exporter is not None:
        provider.add_span_processor(SimpleSpanProcessor(custom_exporter))
    elif cfg.enable_cloud_trace:
        from opentelemetry.exporter.cloud_trace import CloudTraceSpanExporter

        gcp_exporter = CloudTraceSpanExporter(project_id=cfg.google_cloud_project or None)
        provider.add_span_processor(BatchSpanProcessor(gcp_exporter))
    elif cfg.otel_exporter_otlp_endpoint:
        from opentelemetry.exporter.otlp.proto.http.trace_exporter import OTLPSpanExporter

        otlp_exporter = OTLPSpanExporter(endpoint=cfg.otel_exporter_otlp_endpoint)
        provider.add_span_processor(BatchSpanProcessor(otlp_exporter))
    else:
        provider.add_span_processor(BatchSpanProcessor(ConsoleSpanExporter()))

    trace.set_tracer_provider(provider)
    _TRACING_INITIALIZED = True
    return provider


def get_tracer(name: str = "study_coach") -> trace.Tracer:
    """Return an OpenTelemetry tracer for creating linked agent spans."""
    return trace.get_tracer(name)


@contextmanager
def trace_agent_span(
    span_name: str,
    *,
    attributes: dict[str, Any] | None = None,
    tracer_name: str = "study_coach",
) -> Iterator[trace.Span]:
    """Context manager creating a linked OTel span with automatic latency & error attribution.

    Standard span names used across the agent:
    - `agent.session`: End-to-end learner turn
    - `agent.think`: LLM planning / reasoning invocation
    - `agent.tool`: Tool execution & MCP invocation
    - `agent.memory`: Async long-term memory consolidation
    """
    tracer = get_tracer(tracer_name)
    start = time.perf_counter()
    with tracer.start_as_current_span(span_name) as span:
        if attributes:
            for key, val in attributes.items():
                if val is not None:
                    span.set_attribute(key, val)
        try:
            yield span
        except Exception as exc:
            span.record_exception(exc)
            span.set_attribute("error", True)
            span.set_status(Status(StatusCode.ERROR, str(exc)))
            raise
        finally:
            elapsed_ms = (time.perf_counter() - start) * 1000.0
            span.set_attribute("latency_ms", round(elapsed_ms, 2))
