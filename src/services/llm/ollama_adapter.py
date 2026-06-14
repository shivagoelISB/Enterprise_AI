"""LLM abstraction — Ollama (OpenAI-compatible API).

Uses the openai SDK pointed at the local Ollama endpoint so the same
interface works for any OpenAI-compatible provider (Ollama, vLLM, etc.).

Environment variables
---------------------
LLM_BASE_URL    Ollama base URL  (default: http://localhost:11434/v1)
LLM_MODEL       Model to use     (default: qwen2.5:3b)
LLM_TIMEOUT     Request timeout in seconds (default: 300)
LLM_MAX_TOKENS  Default max tokens for completions (default: 1024)
"""

import logging
import os
import time
from typing import Iterator

from openai import OpenAI

from src.observability.metrics import LLM_REQUESTS, LLM_TOKENS, LLM_LATENCY

logger = logging.getLogger(__name__)

LLM_BASE_URL  = os.getenv("LLM_BASE_URL", "http://localhost:11434") + "/v1"
LLM_MODEL     = os.getenv("LLM_MODEL",    "qwen2.5:3b")   # multilingual: Arabic + English, fits in ~2GB RAM
LLM_TIMEOUT   = int(os.getenv("LLM_TIMEOUT",   "300"))
LLM_MAX_TOKENS = int(os.getenv("LLM_MAX_TOKENS", "1024"))

_client: OpenAI | None = None


def get_client() -> OpenAI:
    global _client
    if _client is None:
        _client = OpenAI(base_url=LLM_BASE_URL, api_key="ollama", timeout=LLM_TIMEOUT)
    return _client


def complete(
    prompt: str,
    system: str = "You are a helpful assistant.",
    temperature: float = 0.2,
    max_tokens: int = LLM_MAX_TOKENS,
    model: str | None = None,
) -> str:
    """Send a prompt and return the full response text."""
    client = get_client()
    chosen = model or LLM_MODEL
    logger.debug("LLM request: model=%s, prompt_len=%d", chosen, len(prompt))
    t0 = time.time()
    try:
        response = client.chat.completions.create(
            model=chosen,
            temperature=temperature,
            max_tokens=max_tokens,
            messages=[
                {"role": "system", "content": system},
                {"role": "user",   "content": prompt},
            ],
        )
        LLM_REQUESTS.labels(model=chosen, status="success").inc()
        usage = response.usage
        if usage:
            LLM_TOKENS.labels(model=chosen, type="prompt").inc(usage.prompt_tokens)
            LLM_TOKENS.labels(model=chosen, type="completion").inc(usage.completion_tokens)
        return response.choices[0].message.content.strip()
    except Exception:
        LLM_REQUESTS.labels(model=chosen, status="error").inc()
        raise
    finally:
        LLM_LATENCY.labels(model=chosen).observe(time.time() - t0)


def stream(
    prompt: str,
    system: str = "You are a helpful assistant.",
    temperature: float = 0.2,
    max_tokens: int = LLM_MAX_TOKENS,
    model: str | None = None,
) -> Iterator[str]:
    """Stream response tokens one by one."""
    client = get_client()
    chosen = model or LLM_MODEL
    t0 = time.time()
    try:
        response = client.chat.completions.create(
            model=chosen,
            temperature=temperature,
            max_tokens=max_tokens,
            stream=True,
            stream_options={"include_usage": True},  # Ollama returns usage in final chunk
            messages=[
                {"role": "system", "content": system},
                {"role": "user",   "content": prompt},
            ],
        )
        for chunk in response:
            # Final chunk carries usage stats — record metrics, yield nothing
            if chunk.usage:
                LLM_TOKENS.labels(model=chosen, type="prompt").inc(chunk.usage.prompt_tokens)
                LLM_TOKENS.labels(model=chosen, type="completion").inc(chunk.usage.completion_tokens)
            delta = chunk.choices[0].delta.content if chunk.choices else None
            if delta:
                yield delta
        LLM_REQUESTS.labels(model=chosen, status="success").inc()
    except Exception:
        LLM_REQUESTS.labels(model=chosen, status="error").inc()
        raise
    finally:
        LLM_LATENCY.labels(model=chosen).observe(time.time() - t0)


def active_model() -> str | None:
    """Return the default model name if Ollama is reachable, else None."""
    return LLM_MODEL if check_availability() else None


def list_models() -> list[str]:
    """Return all model ids currently pulled into the Ollama instance."""
    try:
        client = get_client()
        models = client.models.list()
        return sorted(m.id for m in (models.data or []))
    except Exception as exc:
        logger.warning("Ollama list_models failed: %s", exc)
        return []


def check_availability(model: str | None = None) -> bool:
    """Return True if Ollama is reachable and the requested model is pulled."""
    target = model or LLM_MODEL
    try:
        client = get_client()
        models = client.models.list()
        available = [m.id for m in (models.data or [])]
        if target not in available:
            logger.warning(
                "Model '%s' not found in Ollama. Available: %s. "
                "Run: docker exec -it enterprise_ai_ollama ollama pull %s",
                target, available, target,
            )
            return False
        return True
    except Exception as exc:
        logger.warning("Ollama not reachable: %s", exc)
        return False
