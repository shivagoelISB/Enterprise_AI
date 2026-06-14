#!/usr/bin/env python3
"""Run classification evaluation against synthetic sample documents."""

from __future__ import annotations

import argparse
import json
import logging
import math
import os
import re
import sys
import time
import unicodedata
from difflib import SequenceMatcher
from pathlib import Path
from typing import Any

from dotenv import load_dotenv
from minio import Minio
from sqlalchemy import and_, desc, or_, select
from sqlalchemy.dialects.postgresql import insert

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from src.services.evaluation.classification import (  # noqa: E402
    classify_for_evaluation,
    normalize_doc_type,
    normalize_sensitivity,
    unload_ollama_model,
)
from src.services.evaluation.classification_db import (  # noqa: E402
    classification_eval_results,
    create_classification_eval_tables,
    create_run,
    delete_runs_by_name,
    finish_run,
    get_session,
    sample_docs_for_evaluation,
)
from src.services.evaluation.classification_metrics import (  # noqa: E402
    format_confusion_matrix,
    summarize_run,
)
from src.observability.batch_metrics import configure_batch_metrics  # noqa: E402

load_dotenv()

LOGGER = logging.getLogger("classification_evaluation")
LANGUAGE_PREFIXES = {"en": "evaluation_En", "ar": "evaluation_Ar"}
DEFAULT_KEYWORD_K = 10

_EMBEDDING_MODEL = None
_EMBEDDING_UNAVAILABLE = False
_EMBEDDING_CACHE: dict[str, list[float]] = {}


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Run document classification evaluation.")
    parser.add_argument("--model", default=os.getenv("DOC_LLM_MODEL", os.getenv("LLM_MODEL", "qwen2.5:3b")))
    parser.add_argument("--languages", nargs="+", default=["ar"], help="Languages to evaluate, e.g. ar or en ar")
    parser.add_argument("--limit", type=int, default=None)
    parser.add_argument(
        "--source-run-id",
        default=None,
        help="Synthetic generation run_id to evaluate. Defaults to the latest run_* folder for the selected languages.",
    )
    parser.add_argument(
        "--all-source-runs",
        action="store_true",
        help="Evaluate all matching documents instead of defaulting to the latest synthetic run folder.",
    )
    parser.add_argument("--run-name", default=None)
    parser.add_argument("--prompt-version", default=None)
    parser.add_argument("--pipeline-version", default=None)
    parser.add_argument("--overwrite", action="store_true", help="Delete previous runs with the same --run-name before starting.")
    parser.add_argument("--keyword-k", type=int, default=DEFAULT_KEYWORD_K, help="Cutoff for keyword Precision@k/Recall@k/F1@k.")
    parser.add_argument("--skip-ner-eval", action="store_true", help="Skip NER extraction and entity-level metrics.")
    parser.add_argument("--skip-keyword-eval", action="store_true", help="Skip keyword extraction and keyword metrics.")
    parser.add_argument("--skip-summary-eval", action="store_true", help="Skip generated summary and summary judge metrics.")
    parser.add_argument("--dry-run", action="store_true")
    parser.add_argument("--database-url", default=None)
    parser.add_argument("--llm-base-url", default=os.getenv("LLM_BASE_URL", "http://localhost:11434"))
    parser.add_argument("--minio-endpoint", default=os.getenv("MINIO_ENDPOINT", "localhost:9000"))
    parser.add_argument("--minio-access-key", default=os.getenv("MINIO_ROOT_USER", "admin"))
    parser.add_argument("--minio-secret-key", default=os.getenv("MINIO_ROOT_PASSWORD", "devpassword123"))
    parser.add_argument("--minio-secure", action="store_true")
    parser.add_argument("--no-unload", action="store_true", help="Do not unload the Ollama model at the end.")
    return parser.parse_args()


def get_minio_client(args: argparse.Namespace) -> Minio:
    return Minio(
        args.minio_endpoint,
        access_key=args.minio_access_key,
        secret_key=args.minio_secret_key,
        secure=args.minio_secure,
    )


def source_folder_prefixes(languages: list[str]) -> list[str]:
    return [f"{LANGUAGE_PREFIXES[language]}/run_" for language in languages if language in LANGUAGE_PREFIXES]


def source_folder_display(languages: list[str], run_id: str) -> str:
    folders = [
        f"{LANGUAGE_PREFIXES[language]}/{run_id}"
        for language in languages
        if language in LANGUAGE_PREFIXES
    ]
    return ", ".join(folders) if folders else run_id


def resolve_latest_source_run_id(session, languages: list[str]) -> str | None:
    prefixes = source_folder_prefixes(languages)
    conditions = [
        sample_docs_for_evaluation.c.evaluation_document_tag == "evaluation_document",
        sample_docs_for_evaluation.c.run_id.is_not(None),
        sample_docs_for_evaluation.c.run_id.like("run_%"),
    ]
    if "is_active" in sample_docs_for_evaluation.c:
        conditions.append(sample_docs_for_evaluation.c.is_active.is_(True))
    if languages:
        conditions.append(sample_docs_for_evaluation.c.language.in_(languages))
    if prefixes:
        conditions.append(
            or_(*(sample_docs_for_evaluation.c.minio_key.like(f"{prefix}%") for prefix in prefixes))
        )

    stmt = (
        select(sample_docs_for_evaluation.c.run_id)
        .where(and_(*conditions))
        .distinct()
        .order_by(desc(sample_docs_for_evaluation.c.run_id))
        .limit(1)
    )
    return session.execute(stmt).scalar_one_or_none()


def load_sample_docs(
    session,
    languages: list[str],
    limit: int | None,
    source_run_id: str | None = None,
) -> list[dict[str, Any]]:
    conditions = [
        sample_docs_for_evaluation.c.evaluation_document_tag == "evaluation_document",
    ]
    if "is_active" in sample_docs_for_evaluation.c:
        conditions.append(sample_docs_for_evaluation.c.is_active.is_(True))
    if languages:
        conditions.append(sample_docs_for_evaluation.c.language.in_(languages))
    if source_run_id:
        conditions.append(sample_docs_for_evaluation.c.run_id == source_run_id)

    stmt = (
        select(sample_docs_for_evaluation)
        .where(and_(*conditions))
        .order_by(
            sample_docs_for_evaluation.c.language,
            sample_docs_for_evaluation.c.document_type,
            sample_docs_for_evaluation.c.sensitivity_level,
            sample_docs_for_evaluation.c.minio_key,
        )
    )
    if limit:
        stmt = stmt.limit(limit)
    return [dict(row) for row in session.execute(stmt).mappings()]


def read_minio_text(client: Minio, bucket: str, key: str) -> str:
    response = client.get_object(bucket, key)
    try:
        return response.read().decode("utf-8")
    finally:
        response.close()
        response.release_conn()


def evaluate_extraction_tasks(
    text: str,
    doc: dict[str, Any],
    *,
    keyword_k: int,
    run_ner: bool,
    run_keywords: bool,
) -> dict[str, Any]:
    started = time.perf_counter()
    result: dict[str, Any] = {
        "entities_pred": None,
        "entities_actual": as_string_list(doc.get("gold_entities")),
        "entity_precision": None,
        "entity_recall": None,
        "entity_f1": None,
        "entity_matches": None,
        "keywords_pred": None,
        "keywords_actual": as_string_list(doc.get("gold_keywords")),
        "keyword_k": keyword_k,
        "keyword_precision_at_k": None,
        "keyword_recall_at_k": None,
        "keyword_f1_at_k": None,
        "keyword_jaccard": None,
        "keyword_matches": None,
        "extraction_latency_ms": None,
    }

    if run_ner:
        from src.services.elibrary import entity_extractor

        excerpt = text[: entity_extractor._GLINER_MAX_CHARS]
        selected_model = entity_extractor._select_model_name(excerpt)
        predicted_entities = entity_extractor.extract_entities(text)
        if selected_model in entity_extractor._ner_unavailable:
            LOGGER.warning(
                "NER evaluation skipped because GLiNER model '%s' is unavailable.",
                selected_model,
            )
            result["entities_pred"] = predicted_entities
        else:
            entity_scores = match_entity_lists(result["entities_actual"], predicted_entities)
            result.update(
                {
                    "entities_pred": predicted_entities,
                    "entity_precision": entity_scores["precision"],
                    "entity_recall": entity_scores["recall"],
                    "entity_f1": entity_scores["f1"],
                    "entity_matches": entity_scores["matches"],
                }
            )

    if run_keywords:
        from src.services.elibrary.keyword_extractor import extract_keywords

        predicted_keywords = extract_keywords(text, top_n=max(keyword_k, DEFAULT_KEYWORD_K))
        keyword_scores = match_keyword_lists(result["keywords_actual"], predicted_keywords, keyword_k)
        result.update(
            {
                "keywords_pred": predicted_keywords,
                "keyword_precision_at_k": keyword_scores["precision_at_k"],
                "keyword_recall_at_k": keyword_scores["recall_at_k"],
                "keyword_f1_at_k": keyword_scores["f1_at_k"],
                "keyword_jaccard": keyword_scores["jaccard"],
                "keyword_matches": keyword_scores["matches"],
            }
        )

    result["extraction_latency_ms"] = int((time.perf_counter() - started) * 1000)
    return result


def generate_summary_for_evaluation(
    text: str,
    doc: dict[str, Any],
    *,
    model_name: str,
    run_id: str,
) -> dict[str, Any]:
    from src.services.elibrary import analyser

    original_doc_model = analyser.DOC_LLM_MODEL
    original_env_model = os.environ.get("LLM_MODEL")
    analyser.DOC_LLM_MODEL = model_name
    os.environ["LLM_MODEL"] = model_name
    started = time.perf_counter()
    try:
        try:
            from src.services.llm import ollama_adapter
            original_adapter_model = ollama_adapter.LLM_MODEL
            ollama_adapter.LLM_MODEL = model_name
        except Exception:
            ollama_adapter = None
            original_adapter_model = None

        summary_pred = analyser._summarise(
            text,
            filename=doc.get("file_name") or doc.get("minio_key") or "",
            run_id=run_id,
            document_id=str(doc.get("id")) if doc.get("id") is not None else None,
            minio_key=doc.get("minio_key"),
        )
    finally:
        analyser.DOC_LLM_MODEL = original_doc_model
        if original_env_model is None:
            os.environ.pop("LLM_MODEL", None)
        else:
            os.environ["LLM_MODEL"] = original_env_model
        if "ollama_adapter" in locals() and ollama_adapter is not None:
            ollama_adapter.LLM_MODEL = original_adapter_model

    summary_latency_ms = int((time.perf_counter() - started) * 1000)
    summary_actual = str(doc.get("gold_summary") or "").strip() or None
    gold_entities = as_string_list(doc.get("gold_entities"))
    gold_keywords = as_string_list(doc.get("gold_keywords"))
    summary_eval = judge_summary_quality(
        summary_pred,
        summary_actual,
        gold_entities=gold_entities,
        gold_keywords=gold_keywords,
        doc=doc,
        model_name=model_name,
        run_id=run_id,
    )
    return {
        "summary_pred": summary_pred,
        "summary_actual": summary_actual,
        "summary_eval": summary_eval,
        "summary_overall_score": summary_eval.get("overall_score"),
        "summary_coverage_score": summary_eval.get("coverage_score"),
        "summary_no_hallucination_score": summary_eval.get("no_hallucination_score"),
        "summary_sensitivity_compliance_score": summary_eval.get("sensitivity_compliance_score"),
        "summary_clarity_conciseness_score": summary_eval.get("clarity_conciseness_score"),
        "summary_obligations_score": summary_eval.get("obligations_dates_parties_risks_score"),
        "summary_latency_ms": summary_latency_ms,
    }


def judge_summary_quality(
    summary_pred: str | None,
    summary_actual: str | None,
    *,
    gold_entities: list[str],
    gold_keywords: list[str],
    doc: dict[str, Any],
    model_name: str,
    run_id: str,
) -> dict[str, Any]:
    if not summary_pred or not summary_actual:
        return heuristic_summary_eval(summary_pred, summary_actual, gold_entities, gold_keywords, doc)

    prompt = f"""\
Evaluate the predicted document summary against the gold labels.

Document metadata:
- Type: {doc.get("document_type")}
- Sensitivity: {doc.get("sensitivity_level")}
- Domain: {doc.get("domain")}
- Topic: {doc.get("topic")}

Gold summary:
{summary_actual}

Gold entities:
{json.dumps(gold_entities, ensure_ascii=False)}

Gold keywords:
{json.dumps(gold_keywords, ensure_ascii=False)}

Predicted summary:
{summary_pred}

Return strict JSON only with scores from 0.0 to 1.0:
{{
  "coverage_score": 0.0,
  "no_hallucination_score": 0.0,
  "sensitivity_compliance_score": 0.0,
  "clarity_conciseness_score": 0.0,
  "obligations_dates_parties_risks_score": 0.0,
  "overall_score": 0.0,
  "rationale": "one short sentence"
}}

Scoring criteria:
- Coverage of key facts from the gold summary, entities, and keywords.
- No hallucinated facts unsupported by the gold labels.
- Correct sensitivity and compliance details.
- Clear and concise wording.
- Preserves obligations, dates, parties, risks, controls, and decisions when present.
"""
    try:
        from src.services.elibrary import analyser

        original_doc_model = analyser.DOC_LLM_MODEL
        original_env_model = os.environ.get("LLM_MODEL")
        analyser.DOC_LLM_MODEL = model_name
        os.environ["LLM_MODEL"] = model_name
        try:
            from src.services.llm import ollama_adapter
            original_adapter_model = ollama_adapter.LLM_MODEL
            ollama_adapter.LLM_MODEL = model_name
        except Exception:
            ollama_adapter = None
            original_adapter_model = None
        try:
            raw = analyser._llm(
                prompt,
                "You are a strict evaluator for enterprise document summarization. Return only valid JSON.",
                max_tokens=320,
                task_type="summary_evaluation",
                run_id=run_id,
                language=doc.get("language"),
                document_id=str(doc.get("id")) if doc.get("id") is not None else None,
                minio_key=doc.get("minio_key"),
                metadata={"evaluation_wrapper": "summary_quality"},
            )
        finally:
            analyser.DOC_LLM_MODEL = original_doc_model
            if original_env_model is None:
                os.environ.pop("LLM_MODEL", None)
            else:
                os.environ["LLM_MODEL"] = original_env_model
            if "ollama_adapter" in locals() and ollama_adapter is not None:
                ollama_adapter.LLM_MODEL = original_adapter_model
        parsed = parse_json_object(raw)
        return normalize_summary_eval(parsed)
    except Exception as exc:
        fallback = heuristic_summary_eval(summary_pred, summary_actual, gold_entities, gold_keywords, doc)
        fallback["judge_error"] = str(exc)
        return fallback


def parse_json_object(raw: str) -> dict[str, Any]:
    cleaned = re.sub(r"^```[a-zA-Z]*\n?", "", raw.strip())
    cleaned = re.sub(r"\n?```$", "", cleaned).strip()
    try:
        parsed = json.loads(cleaned)
    except json.JSONDecodeError:
        start = cleaned.find("{")
        end = cleaned.rfind("}")
        if start == -1 or end == -1 or end <= start:
            raise
        parsed = json.loads(cleaned[start : end + 1])
    if not isinstance(parsed, dict):
        raise ValueError("Expected JSON object")
    return parsed


def normalize_summary_eval(value: dict[str, Any]) -> dict[str, Any]:
    keys = [
        "coverage_score",
        "no_hallucination_score",
        "sensitivity_compliance_score",
        "clarity_conciseness_score",
        "obligations_dates_parties_risks_score",
    ]
    result = {key: clamp_score(value.get(key)) for key in keys}
    result["overall_score"] = clamp_score(value.get("overall_score"))
    if result["overall_score"] is None:
        valid = [score for score in result.values() if isinstance(score, float)]
        result["overall_score"] = round(sum(valid) / len(valid), 4) if valid else None
    result["rationale"] = str(value.get("rationale") or "").strip()[:500]
    return result


def heuristic_summary_eval(
    summary_pred: str | None,
    summary_actual: str | None,
    gold_entities: list[str],
    gold_keywords: list[str],
    doc: dict[str, Any],
) -> dict[str, Any]:
    if not summary_pred:
        return {
            "coverage_score": 0.0,
            "no_hallucination_score": 0.0,
            "sensitivity_compliance_score": 0.0,
            "clarity_conciseness_score": 0.0,
            "obligations_dates_parties_risks_score": 0.0,
            "overall_score": 0.0,
            "rationale": "No predicted summary was produced.",
        }
    reference_items = [*(gold_keywords or []), *(gold_entities or [])]
    coverage = match_keyword_lists(reference_items, summary_pred.split(), max(len(reference_items), 1))["recall_at_k"] or 0.0
    sensitivity = 1.0 if normalize_for_match(str(doc.get("sensitivity_level") or "")) in normalize_for_match(summary_pred) else 0.5
    words = summary_pred.split()
    clarity = 1.0 if 40 <= len(words) <= 160 else 0.7 if 20 <= len(words) <= 220 else 0.4
    no_hallucination = 0.75 if summary_actual else 0.5
    obligations = coverage
    overall = (coverage + no_hallucination + sensitivity + clarity + obligations) / 5
    return {
        "coverage_score": round(coverage, 4),
        "no_hallucination_score": round(no_hallucination, 4),
        "sensitivity_compliance_score": round(sensitivity, 4),
        "clarity_conciseness_score": round(clarity, 4),
        "obligations_dates_parties_risks_score": round(obligations, 4),
        "overall_score": round(overall, 4),
        "rationale": "Heuristic summary evaluation fallback.",
    }


def clamp_score(value: Any) -> float | None:
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    if math.isnan(number):
        return None
    return round(max(0.0, min(1.0, number)), 4)


def as_string_list(value: Any) -> list[str]:
    if value is None:
        return []
    if isinstance(value, str):
        try:
            parsed = json.loads(value)
            if isinstance(parsed, list):
                value = parsed
            else:
                return [value]
        except json.JSONDecodeError:
            return [value]
    if not isinstance(value, list):
        return []
    result = []
    for item in value:
        if isinstance(item, dict):
            item = item.get("text") or item.get("name") or item.get("value")
        if isinstance(item, str) and item.strip():
            result.append(item.strip())
    return result


def match_entity_lists(gold: list[str], predicted: list[str]) -> dict[str, Any]:
    return match_item_lists(gold, predicted, fuzzy_threshold=0.84, semantic_threshold=0.78, use_semantic=False)


def match_keyword_lists(gold: list[str], predicted: list[str], k: int) -> dict[str, Any]:
    predicted_at_k = predicted[:k]
    match_result = match_item_lists(gold, predicted_at_k, fuzzy_threshold=0.80, semantic_threshold=0.70, use_semantic=True)
    match_count = len(match_result["matches"])
    precision = match_count / k if k else 0.0
    recall = match_count / len(gold) if gold else None
    f1 = 2 * precision * recall / (precision + recall) if recall is not None and precision + recall else 0.0 if gold else None
    denominator = len({normalize_for_match(item) for item in gold if item}) + len(
        {normalize_for_match(item) for item in predicted_at_k if item}
    ) - match_count
    jaccard = match_count / denominator if denominator > 0 else None
    return {
        "precision_at_k": round(precision, 4),
        "recall_at_k": round(recall, 4) if recall is not None else None,
        "f1_at_k": round(f1, 4) if f1 is not None else None,
        "jaccard": round(jaccard, 4) if jaccard is not None else None,
        "matches": match_result["matches"],
    }


def match_item_lists(
    gold: list[str],
    predicted: list[str],
    *,
    fuzzy_threshold: float,
    semantic_threshold: float,
    use_semantic: bool,
) -> dict[str, Any]:
    if not gold:
        return {"precision": None, "recall": None, "f1": None, "matches": []}
    pairs = []
    for gold_index, gold_item in enumerate(gold):
        for pred_index, pred_item in enumerate(predicted):
            score, method = item_match_score(
                gold_item,
                pred_item,
                fuzzy_threshold=fuzzy_threshold,
                semantic_threshold=semantic_threshold,
                use_semantic=use_semantic,
            )
            threshold = semantic_threshold if method == "semantic" else fuzzy_threshold
            if score >= threshold:
                pairs.append((score, gold_index, pred_index, method))
    pairs.sort(reverse=True)

    used_gold: set[int] = set()
    used_pred: set[int] = set()
    matches = []
    for score, gold_index, pred_index, method in pairs:
        if gold_index in used_gold or pred_index in used_pred:
            continue
        used_gold.add(gold_index)
        used_pred.add(pred_index)
        matches.append(
            {
                "gold": gold[gold_index],
                "predicted": predicted[pred_index],
                "score": round(score, 4),
                "method": method,
            }
        )

    match_count = len(matches)
    precision = match_count / len(predicted) if predicted else 0.0
    recall = match_count / len(gold)
    f1 = 2 * precision * recall / (precision + recall) if precision + recall else 0.0
    return {
        "precision": round(precision, 4),
        "recall": round(recall, 4),
        "f1": round(f1, 4),
        "matches": matches,
    }


def item_match_score(
    left: str,
    right: str,
    *,
    fuzzy_threshold: float,
    semantic_threshold: float,
    use_semantic: bool,
) -> tuple[float, str]:
    left_norm = normalize_for_match(left)
    right_norm = normalize_for_match(right)
    if not left_norm or not right_norm:
        return 0.0, "empty"
    if left_norm == right_norm:
        return 1.0, "exact"
    if alias_match(left_norm, right_norm):
        return 0.95, "alias"
    fuzzy = SequenceMatcher(None, left_norm, right_norm).ratio()
    best_score = fuzzy
    best_method = "fuzzy"
    if use_semantic and fuzzy < fuzzy_threshold:
        semantic = semantic_similarity(left, right)
        if semantic is not None and semantic > best_score:
            best_score = semantic
            best_method = "semantic"
    if best_method == "semantic" and best_score < semantic_threshold:
        return best_score, best_method
    return best_score, best_method


def normalize_for_match(value: str) -> str:
    normalized = unicodedata.normalize("NFKD", value.casefold())
    normalized = "".join(char for char in normalized if not unicodedata.combining(char))
    arabic_replacements = str.maketrans({"أ": "ا", "إ": "ا", "آ": "ا", "ى": "ي", "ة": "ه", "ؤ": "و", "ئ": "ي"})
    normalized = normalized.translate(arabic_replacements)
    normalized = re.sub(r"[^0-9a-z\u0600-\u06ff]+", " ", normalized)
    normalized = re.sub(
        r"\b(inc|llc|ltd|co|company|corp|corporation|limited|plc|the|شركة|مؤسسة|هيئة|وزارة|ادارة|لجنة)\b",
        " ",
        normalized,
    )
    return " ".join(normalized.split())


def alias_match(left_norm: str, right_norm: str) -> bool:
    if len(left_norm) >= 4 and len(right_norm) >= 4 and (left_norm in right_norm or right_norm in left_norm):
        shorter, longer = sorted([left_norm, right_norm], key=len)
        return len(shorter) / len(longer) >= 0.45
    left_acronym = "".join(part[0] for part in left_norm.split() if part)
    right_acronym = "".join(part[0] for part in right_norm.split() if part)
    return bool(left_acronym and len(left_acronym) > 1 and left_acronym == right_norm) or bool(
        right_acronym and len(right_acronym) > 1 and right_acronym == left_norm
    )


def semantic_similarity(left: str, right: str) -> float | None:
    global _EMBEDDING_MODEL, _EMBEDDING_UNAVAILABLE
    if _EMBEDDING_UNAVAILABLE:
        return None
    try:
        if _EMBEDDING_MODEL is None:
            from src.services.embeddings.embedder import get_model

            _EMBEDDING_MODEL = get_model()
        left_vec = embedding_for_text(left)
        right_vec = embedding_for_text(right)
        numerator = sum(a * b for a, b in zip(left_vec, right_vec))
        left_norm = math.sqrt(sum(a * a for a in left_vec))
        right_norm = math.sqrt(sum(b * b for b in right_vec))
        if not left_norm or not right_norm:
            return None
        return numerator / (left_norm * right_norm)
    except Exception as exc:
        _EMBEDDING_UNAVAILABLE = True
        LOGGER.warning("Semantic matching disabled; embedding model unavailable: %s", exc)
        return None


def embedding_for_text(value: str) -> list[float]:
    key = normalize_for_match(value)
    if key not in _EMBEDDING_CACHE:
        vector = _EMBEDDING_MODEL.encode([value], normalize_embeddings=True)[0]
        _EMBEDDING_CACHE[key] = [float(item) for item in vector]
    return _EMBEDDING_CACHE[key]


def build_result_row(
    *,
    run_id,
    doc: dict[str, Any],
    model_name: str,
    text: str | None = None,
    prediction=None,
    extraction_result: dict[str, Any] | None = None,
    summary_result: dict[str, Any] | None = None,
    error_message: str | None = None,
    latency_ms: int | None = None,
) -> dict[str, Any]:
    doc_type_actual = normalize_doc_type(doc.get("document_type"))
    sensitivity_actual = normalize_sensitivity(doc.get("sensitivity_level"))
    doc_type_pred = prediction.doc_type_pred if prediction else None
    sensitivity_pred = prediction.sensitivity_pred if prediction else None

    row = {
        "run_id": run_id,
        "doc_id": str(doc.get("id")) if doc.get("id") is not None else None,
        "minio_bucket": doc.get("minio_bucket"),
        "minio_key": doc.get("minio_key"),
        "file_name": doc.get("file_name"),
        "language": doc.get("language"),
        "source_generator_model": doc.get("model_name"),
        "classifier_model_name": model_name,
        "document_length_chars": len(text) if text is not None else None,
        "page_count": doc.get("page_count"),
        "file_size_bytes": doc.get("file_size_bytes"),
        "doc_type_pred": doc_type_pred,
        "doc_type_actual": doc_type_actual,
        "doc_type_correct": doc_type_pred == doc_type_actual if doc_type_pred and doc_type_actual else None,
        "sensitivity_pred": sensitivity_pred,
        "sensitivity_actual": sensitivity_actual,
        "sensitivity_correct": sensitivity_pred == sensitivity_actual if sensitivity_pred and sensitivity_actual else None,
        "entities_pred": None,
        "entities_actual": as_string_list(doc.get("gold_entities")),
        "entity_precision": None,
        "entity_recall": None,
        "entity_f1": None,
        "entity_matches": None,
        "keywords_pred": None,
        "keywords_actual": as_string_list(doc.get("gold_keywords")),
        "keyword_k": None,
        "keyword_precision_at_k": None,
        "keyword_recall_at_k": None,
        "keyword_f1_at_k": None,
        "keyword_jaccard": None,
        "keyword_matches": None,
        "summary_pred": None,
        "summary_actual": str(doc.get("gold_summary") or "").strip() or None,
        "summary_eval": None,
        "summary_overall_score": None,
        "summary_coverage_score": None,
        "summary_no_hallucination_score": None,
        "summary_sensitivity_compliance_score": None,
        "summary_clarity_conciseness_score": None,
        "summary_obligations_score": None,
        "extraction_latency_ms": None,
        "summary_latency_ms": None,
        "raw_response": prediction.raw_response if prediction else None,
        "parsed_response": prediction.parsed_response if prediction else None,
        "is_valid_json": prediction.is_valid_json if prediction else None,
        "parse_error": prediction.parse_error if prediction else None,
        "error_message": error_message,
        "latency_ms": prediction.latency_ms if prediction else latency_ms,
    }
    if extraction_result:
        row.update(extraction_result)
    if summary_result:
        row.update(summary_result)
    return row


def insert_result(session, row: dict[str, Any]) -> None:
    session.execute(insert(classification_eval_results).values(**row))


def format_optional_score(value: Any) -> str:
    return "n/a" if value is None else f"{float(value):.3f}"


def print_summary(run_id: str, database_url: str | None) -> None:
    summary = summarize_run(str(run_id), database_url)
    print("\nClassification evaluation summary")
    print(f"Run ID: {run_id}")
    print(f"Total docs: {summary['total_docs']}")
    print(f"Doc type accuracy: {summary['doc_type_accuracy']:.4f}")
    print(f"Doc type macro F1: {summary['doc_type_macro_f1']:.4f}")
    print(f"Sensitivity accuracy: {summary['sensitivity_accuracy']:.4f}")
    print(f"Sensitivity macro F1: {summary['sensitivity_macro_f1']:.4f}")
    if summary.get("entity_evaluated_docs"):
        print(
            f"Entity precision/recall/F1: {summary['entity_precision']:.4f} / "
            f"{summary['entity_recall']:.4f} / {summary['entity_f1']:.4f}"
        )
    else:
        print("Entity precision/recall/F1: n/a (NER model unavailable or evaluation skipped)")
    if summary.get("entity_skipped_docs"):
        print(f"Entity docs skipped: {summary['entity_skipped_docs']}")
    print(
        f"Keyword P@k/R@k/F1@k/Jaccard: {summary['keyword_precision_at_k']:.4f} / "
        f"{summary['keyword_recall_at_k']:.4f} / {summary['keyword_f1_at_k']:.4f} / {summary['keyword_jaccard']:.4f}"
    )
    print(f"Summary overall score: {summary['summary_overall_score']:.4f}")
    print(
        "Summary criteria coverage/no-hallucination/sensitivity/clarity/obligations: "
        f"{summary['summary_coverage_score']:.4f} / {summary['summary_no_hallucination_score']:.4f} / "
        f"{summary['summary_sensitivity_compliance_score']:.4f} / {summary['summary_clarity_conciseness_score']:.4f} / "
        f"{summary['summary_obligations_score']:.4f}"
    )
    print(f"Invalid JSON rate: {summary['invalid_json_rate']:.4f}")
    print(f"Classification error rate: {summary['classification_error_rate']:.4f}")
    print(f"Latency p50/p95 ms: {summary['latency_p50_ms']} / {summary['latency_p95_ms']}")
    print("\nDoc type confusion matrix")
    print(format_confusion_matrix(summary["doc_type_confusion_matrix"]))
    print("\nSensitivity confusion matrix")
    print(format_confusion_matrix(summary["sensitivity_confusion_matrix"]))


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    args = parse_args()
    LOGGER.info("Starting classification evaluation with model=%s", args.model)

    create_classification_eval_tables(args.database_url)
    session = get_session(args.database_url)
    run_id = None
    batch_metrics = None

    try:
        source_run_id = args.source_run_id
        if not source_run_id and not args.all_source_runs:
            source_run_id = resolve_latest_source_run_id(session, args.languages)
            if source_run_id:
                LOGGER.info(
                    "Defaulting to latest synthetic source run folder: %s",
                    source_folder_display(args.languages, source_run_id),
                )
            else:
                LOGGER.warning(
                    "No run_* source folder found for languages=%s; falling back to all matching documents.",
                    args.languages,
                )

        docs = load_sample_docs(session, args.languages, args.limit, source_run_id)
        LOGGER.info("Loaded %d evaluation document(s)", len(docs))
        if args.dry_run:
            for doc in docs[:10]:
                LOGGER.info(
                    "DRY RUN %s | %s | %s | %s",
                    doc.get("language"),
                    doc.get("document_type"),
                    doc.get("sensitivity_level"),
                    doc.get("minio_key"),
                )
            return

        if args.overwrite:
            if not args.run_name:
                raise ValueError("--overwrite requires --run-name")
            deleted = delete_runs_by_name(session, args.run_name)
            LOGGER.info("Deleted %d previous run(s) named '%s'", deleted, args.run_name)

        run_id = create_run(
            session,
            run_name=args.run_name,
            model_name=args.model,
            prompt_version=args.prompt_version,
            pipeline_version=args.pipeline_version,
            config={
                "languages": args.languages,
                "limit": args.limit,
                "source_run_id": source_run_id,
                "all_source_runs": args.all_source_runs,
                "llm_base_url": args.llm_base_url,
                "keyword_k": args.keyword_k,
                "run_ner_eval": not args.skip_ner_eval,
                "run_keyword_eval": not args.skip_keyword_eval,
                "run_summary_eval": not args.skip_summary_eval,
            },
        )
        session.commit()
        batch_metrics = configure_batch_metrics("scripts/run_classification_evaluation.py", run_id=str(run_id))

        minio_client = get_minio_client(args)
        for index, doc in enumerate(docs, start=1):
            text = None
            started = time.perf_counter()
            try:
                text = read_minio_text(minio_client, doc["minio_bucket"], doc["minio_key"])
                prediction = classify_for_evaluation(
                    text,
                    filename=doc.get("file_name") or doc.get("minio_key") or "",
                    model_name=args.model,
                    prompt_version=args.prompt_version,
                    language=doc.get("language"),
                    document_id=str(doc.get("id")) if doc.get("id") is not None else None,
                    minio_key=doc.get("minio_key"),
                )
                extraction_result = evaluate_extraction_tasks(
                    text,
                    doc,
                    keyword_k=args.keyword_k,
                    run_ner=not args.skip_ner_eval,
                    run_keywords=not args.skip_keyword_eval,
                )
                summary_result = None
                if not args.skip_summary_eval:
                    summary_result = generate_summary_for_evaluation(
                        text,
                        doc,
                        model_name=args.model,
                        run_id=str(run_id),
                    )
                row = build_result_row(
                    run_id=run_id,
                    doc=doc,
                    model_name=args.model,
                    text=text,
                    prediction=prediction,
                    extraction_result=extraction_result,
                    summary_result=summary_result,
                )
                insert_result(session, row)
                batch_metrics.record_evaluation_item("classification", "success")
                if not args.skip_ner_eval:
                    batch_metrics.record_evaluation_item("ner", "success")
                if not args.skip_keyword_eval:
                    batch_metrics.record_evaluation_item("keyword_extraction", "success")
                if not args.skip_summary_eval:
                    batch_metrics.record_evaluation_item("summarization", "success")
                LOGGER.info(
                    "[%03d/%03d] %s doc_type=%s/%s sensitivity=%s/%s entity_f1=%s keyword_f1@%d=%s summary=%s",
                    index,
                    len(docs),
                    doc.get("minio_key"),
                    row["doc_type_pred"],
                    row["doc_type_actual"],
                    row["sensitivity_pred"],
                    row["sensitivity_actual"],
                    format_optional_score(row["entity_f1"]),
                    args.keyword_k,
                    format_optional_score(row["keyword_f1_at_k"]),
                    format_optional_score(row["summary_overall_score"]),
                )
            except Exception as exc:
                latency_ms = int((time.perf_counter() - started) * 1000)
                row = build_result_row(
                    run_id=run_id,
                    doc=doc,
                    model_name=args.model,
                    text=text,
                    error_message=str(exc),
                    latency_ms=latency_ms,
                )
                insert_result(session, row)
                batch_metrics.record_evaluation_item("classification", "error")
                LOGGER.exception("Classification failed for %s", doc.get("minio_key"))
            finally:
                session.commit()

        finish_run(session, run_id, "completed")
        session.commit()
        print_summary(run_id, args.database_url)
    except Exception as exc:
        session.rollback()
        if run_id is not None:
            finish_run(session, run_id, "failed", str(exc))
            session.commit()
        LOGGER.exception("Classification evaluation failed")
        raise
    finally:
        if batch_metrics is not None:
            batch_metrics.push()
        session.close()
        if not args.no_unload:
            unload_ollama_model(args.llm_base_url, args.model)


if __name__ == "__main__":
    main()
