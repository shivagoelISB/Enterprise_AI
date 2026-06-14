"""OpenTelemetry tracing — span helpers for the RAG pipeline.

Initialises a TracerProvider that exports to the OTel Collector via OTLP gRPC.
The collector endpoint is read from OTEL_EXPORTER_OTLP_ENDPOINT (set in docker-compose).

Usage
-----
    from src.observability.tracing import get_tracer

    tracer = get_tracer()
    with tracer.start_as_current_span("my_span") as span:
        span.set_attribute("key", "value")
        ...
"""

import logging
import os

from opentelemetry import trace
from opentelemetry.exporter.otlp.proto.grpc.trace_exporter import OTLPSpanExporter
from opentelemetry.sdk.resources import SERVICE_NAME, Resource
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import BatchSpanProcessor

logger = logging.getLogger(__name__)

_tracer: trace.Tracer | None = None


def _init_tracer() -> trace.Tracer:
    endpoint = os.getenv("OTEL_EXPORTER_OTLP_ENDPOINT", "http://localhost:4317")
    resource = Resource(attributes={SERVICE_NAME: "enterprise-ai-api"})
    provider = TracerProvider(resource=resource)

    try:
        exporter = OTLPSpanExporter(endpoint=endpoint, insecure=True)
        provider.add_span_processor(BatchSpanProcessor(exporter))
        logger.info("OTel tracing initialised — exporting to %s", endpoint)
    except Exception as exc:
        logger.warning("OTel exporter init failed (%s) — tracing disabled", exc)

    trace.set_tracer_provider(provider)
    return trace.get_tracer("enterprise-ai")


def get_tracer() -> trace.Tracer:
    """Return the singleton tracer, initialising on first call."""
    global _tracer
    if _tracer is None:
        _tracer = _init_tracer()
    return _tracer
