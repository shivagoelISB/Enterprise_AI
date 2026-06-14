"""Best-effort Prometheus Pushgateway metrics for short-lived scripts."""

from __future__ import annotations

import logging
import os
import re
import time
from contextlib import contextmanager
from contextvars import ContextVar
from typing import Iterator

from prometheus_client import CollectorRegistry, Counter, Gauge, Histogram, push_to_gateway

logger = logging.getLogger(__name__)

_current: ContextVar["BatchMetrics | None"] = ContextVar("batch_metrics", default=None)


def _default_gateway_url() -> str:
    if os.path.exists("/.dockerenv"):
        return "http://pushgateway:9091"
    return "http://localhost:9092"


def _safe_group_value(value: str | None) -> str:
    text = str(value or "unknown")
    return re.sub(r"[^a-zA-Z0-9_.:-]", "_", text)[:120] or "unknown"


class BatchMetrics:
    """A small isolated registry pushed by one-shot pipeline/eval scripts."""

    def __init__(self, entrypoint: str, run_id: str | None = None) -> None:
        self.entrypoint = entrypoint
        self.run_id = _safe_group_value(run_id or str(int(time.time())))
        self.started = time.perf_counter()
        self.gateway_url = os.getenv("PUSHGATEWAY_URL", _default_gateway_url())
        self.enabled = os.getenv("PROMETHEUS_PUSH_ENABLED", "true").lower() != "false"
        self.registry = CollectorRegistry()
        self._llm_request_totals: dict[tuple[str, str, str], float] = {}
        self._llm_token_totals: dict[tuple[str, str, str], float] = {}

        labelnames = ["model", "status", "task_type", "entrypoint"]
        token_labelnames = ["model", "type", "task_type", "entrypoint"]

        self.llm_requests = Counter(
            "enterprise_ai_batch_llm_requests_total",
            "Total LLM requests recorded by one-shot scripts",
            labelnames,
            registry=self.registry,
        )
        self.llm_request_rate = Gauge(
            "enterprise_ai_batch_llm_requests_per_minute",
            "Completed-run LLM request rate for one-shot scripts",
            labelnames,
            registry=self.registry,
        )
        self.llm_tokens = Counter(
            "enterprise_ai_batch_llm_tokens_total",
            "Total LLM tokens recorded by one-shot scripts",
            token_labelnames,
            registry=self.registry,
        )
        self.llm_token_rate = Gauge(
            "enterprise_ai_batch_llm_tokens_per_minute",
            "Completed-run LLM token rate for one-shot scripts",
            token_labelnames,
            registry=self.registry,
        )
        self.llm_latency = Histogram(
            "enterprise_ai_batch_llm_latency_seconds",
            "LLM latency recorded by one-shot scripts",
            ["model", "task_type", "entrypoint"],
            buckets=[1, 2, 5, 10, 20, 30, 60, 120],
            registry=self.registry,
        )
        self.pipeline_documents = Counter(
            "enterprise_ai_pipeline_documents_total",
            "Documents processed by one-shot pipeline scripts",
            ["entrypoint", "status"],
            registry=self.registry,
        )
        self.evaluation_items = Counter(
            "enterprise_ai_evaluation_items_total",
            "Evaluation items processed by one-shot scripts",
            ["entrypoint", "task_type", "status"],
            registry=self.registry,
        )
        self.run_duration = Gauge(
            "enterprise_ai_batch_run_duration_seconds",
            "Wall-clock duration of the one-shot script run",
            ["entrypoint"],
            registry=self.registry,
        )

    def record_llm_call(
        self,
        *,
        task_type: str,
        model_name: str,
        success: bool,
        input_tokens: int | None = None,
        output_tokens: int | None = None,
        total_tokens: int | None = None,
        latency_ms: int | None = None,
    ) -> None:
        status = "success" if success else "error"
        task = task_type or "unknown"
        model = model_name or "unknown"
        self.llm_requests.labels(model, status, task, self.entrypoint).inc()
        self._llm_request_totals[(model, status, task)] = (
            self._llm_request_totals.get((model, status, task), 0.0) + 1.0
        )

        token_values = {
            "prompt": input_tokens,
            "completion": output_tokens,
        }
        if total_tokens is not None and input_tokens is None and output_tokens is None:
            token_values = {"total": total_tokens}

        for token_type, value in token_values.items():
            if value is None:
                continue
            amount = max(int(value), 0)
            self.llm_tokens.labels(model, token_type, task, self.entrypoint).inc(amount)
            key = (model, token_type, task)
            self._llm_token_totals[key] = self._llm_token_totals.get(key, 0.0) + amount

        if latency_ms is not None:
            self.llm_latency.labels(model, task, self.entrypoint).observe(max(latency_ms, 0) / 1000)

    def record_pipeline_document(self, status: str) -> None:
        self.pipeline_documents.labels(self.entrypoint, status or "unknown").inc()

    def record_evaluation_item(self, task_type: str, status: str) -> None:
        self.evaluation_items.labels(self.entrypoint, task_type or "unknown", status or "unknown").inc()

    def push(self) -> None:
        if not self.enabled:
            return

        elapsed = max(time.perf_counter() - self.started, 0.001)
        minutes = elapsed / 60
        self.run_duration.labels(self.entrypoint).set(elapsed)

        for (model, status, task), total in self._llm_request_totals.items():
            self.llm_request_rate.labels(model, status, task, self.entrypoint).set(total / minutes)
        for (model, token_type, task), total in self._llm_token_totals.items():
            self.llm_token_rate.labels(model, token_type, task, self.entrypoint).set(total / minutes)

        try:
            push_to_gateway(
                self.gateway_url,
                job="enterprise_ai_batch",
                registry=self.registry,
                grouping_key={
                    "script": _safe_group_value(self.entrypoint),
                    "run_id": self.run_id,
                },
            )
        except Exception as exc:
            logger.debug("Prometheus Pushgateway push skipped: %s", exc)


def configure_batch_metrics(entrypoint: str, run_id: str | None = None) -> BatchMetrics:
    metrics = BatchMetrics(entrypoint=entrypoint, run_id=run_id)
    _current.set(metrics)
    return metrics


def current_batch_metrics() -> BatchMetrics | None:
    return _current.get()


def push_current_batch_metrics() -> None:
    metrics = current_batch_metrics()
    if metrics is not None:
        metrics.push()


@contextmanager
def batch_metrics_context(entrypoint: str, run_id: str | None = None) -> Iterator[BatchMetrics]:
    metrics = configure_batch_metrics(entrypoint, run_id)
    try:
        yield metrics
    finally:
        metrics.push()
