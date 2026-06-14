"""Best-effort LLM usage and ESG estimate logging.

Energy and CO2e values in this module are estimates for observability and
comparison. They are not hardware measurements unless caller metadata supplies
measured hardware power.
"""

from __future__ import annotations

import logging
import os
from collections.abc import Mapping
from typing import Any

from sqlalchemy import create_engine, text

from src.data.relational.database import DATABASE_URL

logger = logging.getLogger(__name__)

DEFAULT_LOCAL_POWER_WATTS = float(os.getenv("ESG_LOCAL_LLM_POWER_WATTS", "120"))
DEFAULT_GRID_FACTOR_KG_PER_KWH = float(os.getenv("ESG_GRID_FACTOR_KG_PER_KWH", "0.7"))
DEFAULT_CLOUD_WH_PER_1K_TOKENS = float(os.getenv("ESG_CLOUD_LLM_WH_PER_1K_TOKENS", "0.25"))

_engine = None


def _get_engine():
    global _engine
    if _engine is None:
        _engine = create_engine(DATABASE_URL, pool_pre_ping=True)
    return _engine


def _contains_arabic(text_value: str) -> bool:
    return any("\u0600" <= char <= "\u06ff" for char in text_value)


def estimate_tokens(text_value: str) -> int:
    """Approximate tokens from text when provider usage is unavailable."""
    if not text_value:
        return 0
    divisor = 3 if _contains_arabic(text_value) else 4
    return max(1, round(len(text_value) / divisor))


def estimate_energy_wh(
    provider: str,
    model_name: str,
    latency_ms: int | None,
    total_tokens: int | None,
    metadata: Mapping[str, Any] | None = None,
) -> float | None:
    """Estimate LLM energy use in Wh.

    Local Ollama defaults to a coarse GPU power estimate. Cloud providers use a
    configurable Wh / 1k-token estimate when no hardware data is available.
    """
    metadata = metadata or {}
    provider_name = (provider or "").lower()
    latency_value = max(latency_ms or 0, 0)
    token_value = max(total_tokens or 0, 0)

    if "ollama" in provider_name and "cloud" not in provider_name:
        power_watts = float(metadata.get("power_watts") or DEFAULT_LOCAL_POWER_WATTS)
        return power_watts * latency_value / 3_600_000

    if token_value > 0:
        wh_per_1k_tokens = float(
            metadata.get("wh_per_1k_tokens") or DEFAULT_CLOUD_WH_PER_1K_TOKENS
        )
        return token_value / 1000 * wh_per_1k_tokens

    if latency_value > 0 and metadata.get("power_watts"):
        return float(metadata["power_watts"]) * latency_value / 3_600_000

    return None


def estimate_co2e_g(
    energy_wh: float | None,
    grid_factor_kg_per_kwh: float = DEFAULT_GRID_FACTOR_KG_PER_KWH,
) -> float | None:
    if energy_wh is None:
        return None
    return energy_wh / 1000 * grid_factor_kg_per_kwh * 1000


def _usage_value(usage: Any, *names: str) -> int | None:
    if usage is None:
        return None
    for name in names:
        if isinstance(usage, Mapping) and usage.get(name) is not None:
            return int(usage[name])
        if hasattr(usage, name):
            value = getattr(usage, name)
            if value is not None:
                return int(value)
    return None


def usage_tokens(usage: Any) -> tuple[int | None, int | None, int | None]:
    """Extract OpenAI-style token usage from dicts or SDK objects."""
    input_tokens = _usage_value(usage, "prompt_tokens", "input_tokens")
    output_tokens = _usage_value(usage, "completion_tokens", "output_tokens")
    total_tokens = _usage_value(usage, "total_tokens")
    if total_tokens is None and (input_tokens is not None or output_tokens is not None):
        total_tokens = (input_tokens or 0) + (output_tokens or 0)
    return input_tokens, output_tokens, total_tokens


def log_llm_call(
    *,
    task_type: str,
    provider: str,
    model_name: str,
    run_id: str | None = None,
    language: str | None = None,
    document_id: str | None = None,
    minio_key: str | None = None,
    input_text: str | None = None,
    output_text: str | None = None,
    input_tokens: int | None = None,
    output_tokens: int | None = None,
    total_tokens: int | None = None,
    usage: Any = None,
    latency_ms: int | None = None,
    success: bool = True,
    retry_count: int = 0,
    cache_hit: bool = False,
    error_message: str | None = None,
    metadata: dict[str, Any] | None = None,
    database_url: str | None = None,
) -> None:
    """Persist a single LLM event. All failures are swallowed by design."""
    event_metadata: dict[str, Any] = dict(metadata or {})
    usage_input, usage_output, usage_total = usage_tokens(usage)

    input_tokens = input_tokens if input_tokens is not None else usage_input
    output_tokens = output_tokens if output_tokens is not None else usage_output
    total_tokens = total_tokens if total_tokens is not None else usage_total

    if total_tokens is None:
        estimated_input = estimate_tokens(input_text or "") if input_text is not None else None
        estimated_output = estimate_tokens(output_text or "") if output_text is not None else None
        if estimated_input is not None or estimated_output is not None:
            input_tokens = input_tokens if input_tokens is not None else estimated_input
            output_tokens = output_tokens if output_tokens is not None else estimated_output
            total_tokens = (input_tokens or 0) + (output_tokens or 0)
            event_metadata["token_estimate_used"] = True
    else:
        event_metadata.setdefault("token_estimate_used", False)

    if usage is not None:
        event_metadata.setdefault("raw_usage", _usage_to_metadata(usage))

    if "ollama" in provider.lower() and "cloud" not in provider.lower():
        event_metadata.setdefault("energy_estimate_method", "local_power_x_latency")
        event_metadata.setdefault("default_power_watts_used", "power_watts" not in event_metadata)
    else:
        event_metadata.setdefault("energy_estimate_method", "cloud_tokens_x_default_wh_per_1k")
        event_metadata.setdefault("default_wh_per_1k_tokens", DEFAULT_CLOUD_WH_PER_1K_TOKENS)

    energy_wh = estimate_energy_wh(provider, model_name, latency_ms, total_tokens, event_metadata)
    grid_factor = float(
        event_metadata.get("grid_factor_kg_per_kwh") or DEFAULT_GRID_FACTOR_KG_PER_KWH
    )
    co2e_g = estimate_co2e_g(energy_wh, grid_factor)
    event_metadata.setdefault("co2e_estimate_method", "energy_wh_x_grid_factor")
    event_metadata.setdefault("grid_factor_kg_per_kwh", grid_factor)
    event_metadata.setdefault("estimate_notice", "Energy and CO2e are estimates, not measurements.")

    try:
        from src.observability.batch_metrics import current_batch_metrics

        metrics = current_batch_metrics()
        if metrics is not None:
            metrics.record_llm_call(
                task_type=task_type,
                model_name=model_name,
                success=success,
                input_tokens=input_tokens,
                output_tokens=output_tokens,
                total_tokens=total_tokens,
                latency_ms=latency_ms,
            )
    except Exception as exc:
        logger.debug("Batch LLM metrics skipped: %s", exc)

    statement = text(
        """
        INSERT INTO llm_call_events (
            run_id, task_type, provider, model_name, language, document_id,
            minio_key, input_tokens, output_tokens, total_tokens, latency_ms,
            success, retry_count, cache_hit, error_message, estimated_energy_wh,
            estimated_co2e_g, metadata
        ) VALUES (
            :run_id, :task_type, :provider, :model_name, :language, :document_id,
            :minio_key, :input_tokens, :output_tokens, :total_tokens, :latency_ms,
            :success, :retry_count, :cache_hit, :error_message, :estimated_energy_wh,
            :estimated_co2e_g, CAST(:metadata AS JSONB)
        )
        """
    )

    try:
        engine = create_engine(database_url, pool_pre_ping=True) if database_url else _get_engine()
        with engine.begin() as conn:
            conn.execute(
                statement,
                {
                    "run_id": run_id,
                    "task_type": task_type,
                    "provider": provider,
                    "model_name": model_name,
                    "language": language,
                    "document_id": document_id,
                    "minio_key": minio_key,
                    "input_tokens": input_tokens,
                    "output_tokens": output_tokens,
                    "total_tokens": total_tokens,
                    "latency_ms": latency_ms,
                    "success": success,
                    "retry_count": retry_count,
                    "cache_hit": cache_hit,
                    "error_message": error_message,
                    "estimated_energy_wh": energy_wh,
                    "estimated_co2e_g": co2e_g,
                    "metadata": _json_dumps(event_metadata),
                },
            )
    except Exception as exc:
        logger.debug("LLM usage logging skipped: %s", exc)


def summarize_llm_usage(
    run_id: str | None = None,
    task_type: str | None = None,
    database_url: str | None = None,
) -> list[dict[str, Any]]:
    """Read aggregate run summaries from the SQL view."""
    filters = []
    params: dict[str, Any] = {}
    if run_id is not None:
        filters.append("run_id = :run_id")
        params["run_id"] = run_id
    if task_type is not None:
        filters.append("task_type = :task_type")
        params["task_type"] = task_type

    where_clause = f"WHERE {' AND '.join(filters)}" if filters else ""
    statement = text(f"SELECT * FROM llm_usage_run_summary {where_clause}")
    engine = create_engine(database_url, pool_pre_ping=True) if database_url else _get_engine()
    with engine.connect() as conn:
        return [dict(row._mapping) for row in conn.execute(statement, params)]


def _usage_to_metadata(usage: Any) -> dict[str, Any]:
    if isinstance(usage, Mapping):
        return dict(usage)
    if hasattr(usage, "model_dump"):
        return usage.model_dump()
    return {
        "prompt_tokens": _usage_value(usage, "prompt_tokens", "input_tokens"),
        "completion_tokens": _usage_value(usage, "completion_tokens", "output_tokens"),
        "total_tokens": _usage_value(usage, "total_tokens"),
    }


def _json_dumps(value: dict[str, Any]) -> str:
    import json

    return json.dumps(value, ensure_ascii=False, default=str)
