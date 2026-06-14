"""Classification evaluation wrapper around the existing document analyser."""

from __future__ import annotations

import json
import os
import time
import urllib.error
import urllib.request
from dataclasses import dataclass
from typing import Any


@dataclass
class ClassificationPrediction:
    doc_type_pred: str | None
    sensitivity_pred: str | None
    raw_response: dict[str, Any]
    parsed_response: dict[str, Any] | None
    is_valid_json: bool
    parse_error: str | None
    latency_ms: int


def normalize_doc_type(value: Any) -> str | None:
    valid = {"policy", "report", "contract", "memo", "spreadsheet", "slides", "other"}
    normalized = str(value).strip().lower() if value is not None else ""
    return normalized if normalized in valid else None


def normalize_sensitivity(value: Any) -> str | None:
    valid = {"public", "internal", "confidential", "restricted"}
    normalized = str(value).strip().lower() if value is not None else ""
    return normalized if normalized in valid else None


def classify_for_evaluation(
    text: str,
    *,
    filename: str,
    model_name: str,
    prompt_version: str | None = None,
    language: str | None = None,
    document_id: str | None = None,
    minio_key: str | None = None,
) -> ClassificationPrediction:
    """Run the existing LLM classification prompt/parser with diagnostics."""
    from src.services.elibrary import analyser

    original_doc_model = analyser.DOC_LLM_MODEL
    original_env_model = os.environ.get("LLM_MODEL")
    analyser.DOC_LLM_MODEL = model_name
    os.environ["LLM_MODEL"] = model_name
    try:
        try:
            from src.services.llm import ollama_adapter
            original_adapter_model = ollama_adapter.LLM_MODEL
            ollama_adapter.LLM_MODEL = model_name
        except Exception:
            ollama_adapter = None
            original_adapter_model = None

        excerpt = text[: analyser._CLASSIFICATION_CHARS]
        hint = f"Filename: {filename}\n\n" if filename else ""
        prompt = f"{hint}Document:\n\n{excerpt}\n\nReturn JSON."

        started = time.perf_counter()
        raw_text = analyser._llm(
            prompt,
            analyser._CLASSIFICATION_SYSTEM,
            max_tokens=128,
            task_type="classification",
            language=language,
            document_id=document_id,
            minio_key=minio_key,
            metadata={
                "prompt_version": prompt_version,
                "evaluation_wrapper": "classification",
            },
        )
        latency_ms = int((time.perf_counter() - started) * 1000)

        cleaned = analyser._strip_fences(raw_text)
        is_valid_json = True
        parse_error = None
        try:
            parsed = json.loads(cleaned)
        except json.JSONDecodeError as exc:
            is_valid_json = False
            parse_error = str(exc)
            parsed = analyser._parse_json(raw_text, "classification_eval")

        parsed_dict = parsed if isinstance(parsed, dict) else None
        return ClassificationPrediction(
            doc_type_pred=normalize_doc_type((parsed_dict or {}).get("doc_type")),
            sensitivity_pred=normalize_sensitivity((parsed_dict or {}).get("sensitivity_level")),
            raw_response={
                "text": raw_text,
                "prompt_version": prompt_version,
                "model_name": model_name,
            },
            parsed_response=parsed_dict,
            is_valid_json=is_valid_json,
            parse_error=parse_error if not is_valid_json else None,
            latency_ms=latency_ms,
        )
    finally:
        analyser.DOC_LLM_MODEL = original_doc_model
        if original_env_model is None:
            os.environ.pop("LLM_MODEL", None)
        else:
            os.environ["LLM_MODEL"] = original_env_model
        if "ollama_adapter" in locals() and ollama_adapter is not None:
            ollama_adapter.LLM_MODEL = original_adapter_model


def unload_ollama_model(base_url: str, model_name: str) -> None:
    trimmed = base_url.rstrip("/")
    ollama_url = trimmed[:-3] if trimmed.endswith("/v1") else trimmed
    payload = json.dumps({"model": model_name, "keep_alive": 0}).encode("utf-8")
    request = urllib.request.Request(
        f"{ollama_url}/api/generate",
        data=payload,
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    try:
        with urllib.request.urlopen(request, timeout=30) as response:
            response.read()
    except (urllib.error.URLError, TimeoutError, OSError):
        # Best effort only; evaluation results should not fail because unload failed.
        return
