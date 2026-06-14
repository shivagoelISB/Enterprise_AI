#!/usr/bin/env python3
"""Run Meeting Intelligence evaluation against synthetic meeting fixtures.

This is the foundation runner: task implementations are placeholders, but the
dataset loading, run lifecycle, per-meeting result persistence, and diagnostics
shape are in place for summary, decisions, action items, open questions, and
speaker attribution evaluation.
"""

from __future__ import annotations

import argparse
import json
import logging
import math
import os
import re
import sys
import time
import urllib.parse
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from dotenv import load_dotenv
from sqlalchemy import (
    BigInteger,
    Boolean,
    Column,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    MetaData,
    String,
    Table,
    Text,
    and_,
    create_engine,
    select,
    text as sql_text,
)
from sqlalchemy.dialects.postgresql import JSONB, UUID, insert
from sqlalchemy.orm import Session, sessionmaker

try:
    from openai import OpenAI
except ModuleNotFoundError:
    OpenAI = None

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

load_dotenv()

LOGGER = logging.getLogger("meeting_intelligence_evaluation")
TASK_CHOICES = ["summary", "decisions", "action_items", "open_questions", "speaker_attribution", "all"]
ALL_TASKS = ["summary", "decisions", "action_items", "open_questions", "speaker_attribution"]
HYBRID_MATCH_THRESHOLD = 0.7
_semantic_embedding_cache: dict[str, list[float] | None] = {}
_semantic_embedding_warning_logged = False

from src.observability.batch_metrics import configure_batch_metrics  # noqa: E402

metadata = MetaData()

sample_meetings_for_evaluation = Table(
    "sample_meetings_for_evaluation",
    metadata,
    Column("id", UUID(as_uuid=True), primary_key=True),
    Column("run_id", Text, nullable=False),
    Column("minio_bucket", Text, nullable=False),
    Column("minio_key", Text, nullable=False),
    Column("file_name", Text, nullable=False),
    Column("meeting_title", Text, nullable=False),
    Column("meeting_type", Text, nullable=False),
    Column("language", Text, nullable=False),
    Column("duration_minutes", Integer, nullable=False),
    Column("speaker_count", Integer, nullable=False),
    Column("speakers", JSONB, nullable=False),
    Column("transcript_segments", JSONB, nullable=False),
    Column("full_transcript", Text, nullable=False),
    Column("gold_summary", Text),
    Column("gold_decisions", JSONB),
    Column("gold_action_items", JSONB),
    Column("gold_open_questions", JSONB),
    Column("noise_level", Text),
    Column("noise_profile", JSONB),
    Column("model_name", Text, nullable=False),
    Column("prompt_version", Text),
    Column("file_size_bytes", BigInteger, nullable=False),
    Column("content_sha256", Text, nullable=False),
    Column("created_at", DateTime(timezone=True), nullable=False),
    Column("uploaded_at", DateTime(timezone=True), nullable=False),
    Column("is_active", Boolean, nullable=False),
)

meeting_eval_runs = Table(
    "meeting_eval_runs",
    metadata,
    Column("run_id", UUID(as_uuid=True), primary_key=True, server_default=sql_text("gen_random_uuid()")),
    Column("run_name", Text),
    Column("dataset_run_id", Text),
    Column("dataset_name", Text, nullable=False, server_default="sample_meetings_for_evaluation"),
    Column("model_name", Text, nullable=False),
    Column("provider", Text, nullable=False, server_default="ollama"),
    Column("prompt_version", Text),
    Column("config", JSONB, nullable=False, server_default=sql_text("'{}'::jsonb")),
    Column("status", Text, nullable=False, server_default="running"),
    Column("started_at", DateTime(timezone=True), nullable=False, server_default=sql_text("now()")),
    Column("completed_at", DateTime(timezone=True)),
    Column("error_message", Text),
)

meeting_eval_results = Table(
    "meeting_eval_results",
    metadata,
    Column("id", UUID(as_uuid=True), primary_key=True, server_default=sql_text("gen_random_uuid()")),
    Column("eval_run_id", UUID(as_uuid=True), ForeignKey("meeting_eval_runs.run_id", ondelete="CASCADE"), nullable=False),
    Column("meeting_id", Text, nullable=False),
    Column("source_run_id", Text),
    Column("minio_key", Text),
    Column("language", Text),
    Column("meeting_type", Text),
    Column("noise_level", Text),
    Column("model_name", Text, nullable=False),
    Column("provider", Text, nullable=False),
    Column("summary_pred", Text),
    Column("decisions_pred", JSONB),
    Column("action_items_pred", JSONB),
    Column("open_questions_pred", JSONB),
    Column("speaker_attribution_pred", JSONB),
    Column("gold_summary", Text),
    Column("gold_decisions", JSONB),
    Column("gold_action_items", JSONB),
    Column("gold_open_questions", JSONB),
    Column("speakers", JSONB),
    Column("raw_response", JSONB),
    Column("parsed_response", JSONB),
    Column("is_valid_json", Boolean),
    Column("parse_error", Text),
    Column("latency_ms", Integer),
    Column("error_message", Text),
    Column("created_at", DateTime(timezone=True), nullable=False, server_default=sql_text("now()")),
    Index("idx_meeting_eval_results_eval_run_id", "eval_run_id"),
    Index("idx_meeting_eval_results_meeting_id", "meeting_id"),
    Index("idx_meeting_eval_results_language", "language"),
    Index("idx_meeting_eval_results_meeting_type", "meeting_type"),
    Index("idx_meeting_eval_results_noise_level", "noise_level"),
    Index("idx_meeting_eval_results_model_name", "model_name"),
)


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Run Meeting Intelligence evaluation.")
    parser.add_argument("--model", default=os.getenv("MEETING_EVAL_MODEL", os.getenv("LLM_MODEL", "qwen2.5:3b")))
    parser.add_argument("--provider", default=os.getenv("LLM_PROVIDER", "ollama"))
    parser.add_argument("--base-url", default=os.getenv("LLM_BASE_URL", "http://localhost:11434"))
    parser.add_argument("--dataset-run-id", default=None)
    parser.add_argument("--languages", nargs="+", default=None)
    parser.add_argument("--meeting-types", nargs="+", default=None)
    parser.add_argument("--noise-levels", nargs="+", default=None)
    parser.add_argument("--limit", type=int, default=None)
    parser.add_argument("--run-name", default=None)
    parser.add_argument("--prompt-version", default=None)
    parser.add_argument("--tasks", nargs="+", choices=TASK_CHOICES, default=["all"])
    parser.add_argument(
        "--combined-extraction",
        action="store_true",
        help="Extract summary, decisions, action items, open questions, and speaker attribution in one LLM call.",
    )
    parser.add_argument("--dry-run", action="store_true")
    parser.add_argument("--database-url", default=default_database_url())
    return parser.parse_args()


def default_database_url() -> str:
    if os.getenv("DATABASE_URL"):
        return os.environ["DATABASE_URL"]
    user = urllib.parse.quote_plus(os.getenv("POSTGRES_USER", "aiuser"))
    password = urllib.parse.quote_plus(os.getenv("POSTGRES_PASSWORD", "postgres123"))
    host = os.getenv("POSTGRES_HOST", "localhost")
    port = os.getenv("POSTGRES_PORT", "5432")
    database = os.getenv("POSTGRES_DB", "enterprise_ai")
    return f"postgresql://{user}:{password}@{host}:{port}/{database}"


def get_session(database_url: str) -> Session:
    engine = create_engine(database_url, pool_pre_ping=True)
    metadata.create_all(engine, tables=[meeting_eval_runs, meeting_eval_results])
    return sessionmaker(bind=engine)()


def normalize_tasks(tasks: list[str]) -> list[str]:
    if "all" in tasks:
        return ALL_TASKS
    return tasks


def load_meetings(
    session: Session,
    *,
    dataset_run_id: str | None,
    languages: list[str] | None,
    meeting_types: list[str] | None,
    noise_levels: list[str] | None,
    limit: int | None,
) -> list[dict[str, Any]]:
    conditions = []
    if "is_active" in sample_meetings_for_evaluation.c:
        conditions.append(sample_meetings_for_evaluation.c.is_active.is_(True))
    if dataset_run_id:
        conditions.append(sample_meetings_for_evaluation.c.run_id == dataset_run_id)
    if languages:
        conditions.append(sample_meetings_for_evaluation.c.language.in_(languages))
    if meeting_types:
        conditions.append(sample_meetings_for_evaluation.c.meeting_type.in_(meeting_types))
    if noise_levels:
        conditions.append(sample_meetings_for_evaluation.c.noise_level.in_(noise_levels))

    stmt = select(sample_meetings_for_evaluation)
    if conditions:
        stmt = stmt.where(and_(*conditions))
    stmt = stmt.order_by(
        sample_meetings_for_evaluation.c.run_id,
        sample_meetings_for_evaluation.c.language,
        sample_meetings_for_evaluation.c.meeting_type,
        sample_meetings_for_evaluation.c.minio_key,
    )
    if limit:
        stmt = stmt.limit(limit)
    return [dict(row) for row in session.execute(stmt).mappings()]


def create_eval_run(session: Session, args: argparse.Namespace, tasks: list[str]) -> uuid.UUID:
    run_id = uuid.uuid4()
    session.execute(
        meeting_eval_runs.insert().values(
            run_id=run_id,
            run_name=args.run_name,
            dataset_run_id=args.dataset_run_id,
            dataset_name="sample_meetings_for_evaluation",
            model_name=args.model,
            provider=args.provider,
            prompt_version=args.prompt_version,
            config={
                "base_url": args.base_url,
                "languages": args.languages,
                "meeting_types": args.meeting_types,
                "noise_levels": args.noise_levels,
                "limit": args.limit,
                "tasks": tasks,
                "combined_extraction": args.combined_extraction,
            },
            status="running",
            started_at=datetime.now(timezone.utc),
        )
    )
    return run_id


def finish_eval_run(session: Session, run_id: uuid.UUID, status: str, error_message: str | None = None) -> None:
    session.execute(
        meeting_eval_runs.update()
        .where(meeting_eval_runs.c.run_id == run_id)
        .values(status=status, completed_at=datetime.now(timezone.utc), error_message=error_message)
    )


def openai_base_url(base_url: str) -> str:
    trimmed = base_url.rstrip("/")
    return trimmed if trimmed.endswith("/v1") else f"{trimmed}/v1"


def strip_json_fences(text_value: str) -> str:
    cleaned = text_value.strip()
    cleaned = re.sub(r"^```[a-zA-Z]*\n?", "", cleaned)
    cleaned = re.sub(r"\n?```$", "", cleaned)
    return cleaned.strip()


def parse_json_response(raw_text: str) -> tuple[dict[str, Any] | None, str | None]:
    cleaned = strip_json_fences(raw_text)
    try:
        parsed = json.loads(cleaned)
        return parsed if isinstance(parsed, dict) else None, None if isinstance(parsed, dict) else "JSON root is not an object"
    except json.JSONDecodeError as exc:
        start = cleaned.find("{")
        end = cleaned.rfind("}")
        if start != -1 and end != -1 and end > start:
            try:
                parsed = json.loads(cleaned[start : end + 1])
                return parsed if isinstance(parsed, dict) else None, None if isinstance(parsed, dict) else "JSON root is not an object"
            except json.JSONDecodeError:
                pass
        return None, str(exc)


def contains_arabic_chars(text_value: str | None) -> bool:
    return any("\u0600" <= char <= "\u06ff" for char in (text_value or ""))


def summary_metrics(summary: str | None) -> dict[str, Any]:
    return {
        "summary_length_words": len((summary or "").split()),
        "contains_arabic_chars": contains_arabic_chars(summary),
        "summary_empty": not bool((summary or "").strip()),
    }


def source_quote_is_exact(source_quote: str | None, transcript: str | None) -> bool:
    quote = str(source_quote or "").strip()
    return bool(quote and transcript and quote in transcript)


def speaker_name_by_id(meeting: dict[str, Any]) -> dict[str, str]:
    speakers = meeting.get("speakers") or []
    if not isinstance(speakers, list):
        return {}
    mapping = {}
    for speaker in speakers:
        if not isinstance(speaker, dict):
            continue
        speaker_id = str(speaker.get("speaker_id") or "").strip()
        display_name = str(speaker.get("display_name") or speaker.get("speaker_name") or "").strip()
        if speaker_id:
            mapping[speaker_id] = display_name
    return mapping


def valid_speaker_ids(meeting: dict[str, Any]) -> set[str]:
    return set(speaker_name_by_id(meeting))


def speaker_id_by_normalized_name(meeting: dict[str, Any]) -> dict[str, str]:
    speakers = meeting.get("speakers") or []
    if not isinstance(speakers, list):
        return {}
    mapping = {}
    for speaker in speakers:
        if not isinstance(speaker, dict):
            continue
        speaker_id = str(speaker.get("speaker_id") or "").strip()
        if not speaker_id:
            continue
        for name_key in ("display_name", "speaker_name", "name"):
            speaker_name = normalize_match_text(speaker.get(name_key))
            if speaker_name:
                mapping[speaker_name] = speaker_id
    return mapping


def speaker_reference_to_id(value: Any, meeting: dict[str, Any]) -> str | None:
    text_value = normalize_nullable_string(value)
    if text_value is None:
        return None
    speaker_id = text_value.strip().upper()
    if speaker_id in valid_speaker_ids(meeting):
        return speaker_id
    return speaker_id_by_normalized_name(meeting).get(normalize_match_text(text_value))


def speaker_display_name(value: Any, meeting: dict[str, Any]) -> str | None:
    speaker_id = speaker_reference_to_id(value, meeting)
    if speaker_id is None:
        return normalize_nullable_string(value)
    return speaker_name_by_id(meeting).get(speaker_id) or speaker_id


def normalize_speaker_id(value: Any, meeting: dict[str, Any]) -> str | None:
    text_value = normalize_nullable_string(value)
    if text_value is None:
        return None
    speaker_id = text_value.strip().upper()
    return speaker_id if speaker_id in valid_speaker_ids(meeting) else None


def meeting_transcript_context(meeting: dict[str, Any]) -> str:
    """Build chunked transcript context, preferring MeetingChunker over token fallback."""
    segments = meeting.get("transcript_segments") or []
    full_transcript = meeting.get("full_transcript") or ""
    names = speaker_name_by_id(meeting)
    if not isinstance(segments, list) or not segments:
        return full_transcript

    try:
        from src.services.chunking.base import ChunkingConfig
        from src.services.chunking.meeting import MeetingChunker
        from src.services.chunking.models import DocType, Document, SourceType, SpeakerTurn, StructureMetadata

        turns = []
        raw_segments = []
        for segment in segments:
            if not isinstance(segment, dict):
                continue
            speaker_id = str(segment.get("speaker_id") or "").strip()
            text_value = str(segment.get("text") or "").strip()
            if not text_value:
                continue
            start_ms = segment.get("start_time_ms")
            end_ms = segment.get("end_time_ms")
            turns.append(
                SpeakerTurn(
                    speaker=speaker_id or str(segment.get("speaker_name") or "").strip(),
                    text=text_value,
                    start_time_ms=int(start_ms) if start_ms is not None else None,
                    end_time_ms=int(end_ms) if end_ms is not None else None,
                )
            )
            raw_segments.append(
                {
                    "speaker": speaker_id or str(segment.get("speaker_name") or "").strip(),
                    "text": text_value,
                    "start_ms": int(start_ms) if start_ms is not None else 0,
                    "end_ms": int(end_ms) if end_ms is not None else 0,
                }
            )
        document = Document(
            doc_id=str(meeting.get("id") or meeting.get("minio_key") or "meeting"),
            source_type=SourceType.TRANSCRIPT,
            doc_type=DocType.TRANSCRIPT,
            title=str(meeting.get("meeting_title") or "Meeting transcript"),
            language=str(meeting.get("language") or "mixed"),
            text=full_transcript,
            structure=StructureMetadata(speaker_turns=turns),
            metadata={"segments": raw_segments},
        )
        chunks = MeetingChunker(ChunkingConfig(max_tokens=700, min_tokens=25, overlap_fraction=0.05)).chunk(document)
    except Exception:
        LOGGER.debug("MeetingChunker unavailable; falling back to token chunking.", exc_info=True)
        chunks = []

    if not chunks:
        try:
            from src.services.chunking.base import ChunkingConfig
            from src.services.chunking.fallback import FallbackTokenChunker
            from src.services.chunking.models import DocType, Document, SourceType

            fallback_document = Document(
                doc_id=str(meeting.get("id") or meeting.get("minio_key") or "meeting"),
                source_type=SourceType.TRANSCRIPT,
                doc_type=DocType.TRANSCRIPT,
                title=str(meeting.get("meeting_title") or "Meeting transcript"),
                language=str(meeting.get("language") or "mixed"),
                text=full_transcript,
            )
            chunks = FallbackTokenChunker(ChunkingConfig(max_tokens=700, min_tokens=25, overlap_fraction=0.05)).chunk(
                fallback_document
            )
        except Exception:
            LOGGER.debug("Fallback transcript chunking unavailable; using raw transcript context.", exc_info=True)
            return full_transcript

    formatted = []
    for index, chunk in enumerate(chunks, start=1):
        speaker = chunk.speaker or "unknown"
        display_name = names.get(speaker, "")
        time_range = ""
        if chunk.start_time_ms is not None or chunk.end_time_ms is not None:
            time_range = f" time={chunk.start_time_ms or 0}-{chunk.end_time_ms or 0}ms"
        label = f"[chunk {index:03d} speaker={speaker}"
        if display_name:
            label += f" name={display_name}"
        label += f"{time_range}]"
        formatted.append(f"{label}\n{chunk.original_text or chunk.text}")
    return "\n\n".join(formatted)


def build_summary_prompt(meeting: dict[str, Any], prompt_version: str | None) -> str:
    speakers = json.dumps(meeting.get("speakers") or [], ensure_ascii=False)
    transcript_context = meeting_transcript_context(meeting)
    return f"""\
Summarize this enterprise meeting transcript for Meeting Intelligence evaluation.

Output valid JSON only with exactly this schema:
{{
  "summary": "4-6 sentence English summary",
  "key_topics": ["..."],
  "limitations": ["any uncertainty or missing info"]
}}

Rules:
- Always write the summary in English, even if the transcript is Arabic or mixed.
- Do not invent facts.
- Mention major decisions and action themes only if present.
- Preserve important names, owners, dates, and numbers.
- If the transcript is unclear, noisy, interrupted, or missing information, state uncertainty in limitations.

Prompt version: {prompt_version or "default"}
Meeting title: {meeting.get("meeting_title") or ""}
Meeting type: {meeting.get("meeting_type") or ""}
Language: {meeting.get("language") or ""}
Speakers JSON: {speakers}

Chunked transcript:
{transcript_context}
"""


def generate_meeting_summary(
    meeting: dict[str, Any],
    model_name: str,
    provider: str,
    base_url: str,
    prompt_version: str | None,
) -> dict[str, Any]:
    """Generate an English meeting summary and return storage-ready diagnostics."""
    if OpenAI is None:
        return {
            "summary_pred": None,
            "raw_response": {"summary": None},
            "parsed_response": {"summary": None, "metrics": summary_metrics(None)},
            "is_valid_json": False,
            "parse_error": "The 'openai' package is required for summary generation.",
            "latency_ms": 0,
            "error_message": None,
        }

    prompt = build_summary_prompt(meeting, prompt_version)
    started = time.perf_counter()
    raw_text = ""
    usage = None
    success = False
    error_message = None
    try:
        client = OpenAI(base_url=openai_base_url(base_url), api_key=provider, timeout=int(os.getenv("LLM_TIMEOUT", "300")))
        response = client.chat.completions.create(
            model=model_name,
            temperature=0.1,
            max_tokens=700,
            messages=[
                {
                    "role": "system",
                    "content": "You are a careful meeting analyst. Return strict JSON only.",
                },
                {"role": "user", "content": prompt},
            ],
        )
        usage = response.usage
        raw_text = (response.choices[0].message.content or "").strip()
        parsed, parse_error = parse_json_response(raw_text)
        summary = str((parsed or {}).get("summary") or "").strip() if parsed else None
        parsed_response = dict(parsed or {})
        parsed_response["metrics"] = summary_metrics(summary)
        success = parse_error is None
        return {
            "summary_pred": summary or None,
            "raw_response": {"summary": raw_text},
            "parsed_response": {"summary": parsed_response},
            "is_valid_json": parse_error is None,
            "parse_error": parse_error,
            "latency_ms": int((time.perf_counter() - started) * 1000),
            "error_message": None,
            "_llm_prompt": prompt,
            "_llm_output": raw_text,
            "_llm_usage": usage,
        }
    except Exception as exc:
        error_message = str(exc)
        return {
            "summary_pred": None,
            "raw_response": {"summary": raw_text},
            "parsed_response": {"summary": None, "metrics": summary_metrics(None)},
            "is_valid_json": False,
            "parse_error": None,
            "latency_ms": int((time.perf_counter() - started) * 1000),
            "error_message": error_message,
            "_llm_prompt": prompt,
            "_llm_output": raw_text,
            "_llm_usage": usage,
        }
    finally:
        log_meeting_summary_event(
            meeting=meeting,
            provider=provider,
            model_name=model_name,
            prompt=prompt,
            output=raw_text,
            usage=usage,
            latency_ms=int((time.perf_counter() - started) * 1000),
            success=success and error_message is None,
            error_message=error_message,
            prompt_version=prompt_version,
        )


def log_meeting_summary_event(
    *,
    meeting: dict[str, Any],
    provider: str,
    model_name: str,
    prompt: str,
    output: str | None,
    usage: Any,
    latency_ms: int,
    success: bool,
    error_message: str | None,
    prompt_version: str | None,
) -> None:
    try:
        from src.observability.llm_usage import log_llm_call

        log_llm_call(
            task_type="meeting_summary",
            provider=provider,
            model_name=model_name,
            run_id=meeting.get("run_id"),
            language=meeting.get("language"),
            document_id=str(meeting.get("id")),
            minio_key=meeting.get("minio_key"),
            input_text=prompt,
            output_text=output,
            usage=usage,
            latency_ms=latency_ms,
            success=success,
            error_message=error_message,
            metadata={
                "source_run_id": meeting.get("run_id"),
                "meeting_type": meeting.get("meeting_type"),
                "noise_level": meeting.get("noise_level"),
                "prompt_version": prompt_version,
            },
        )
    except Exception:
        LOGGER.debug("Meeting summary LLM usage logging failed", exc_info=True)


def normalize_match_text(text_value: str | None) -> str:
    text_value = (text_value or "").lower()
    text_value = re.sub(r"[^\w\s\u0600-\u06ff]", " ", text_value)
    return " ".join(text_value.split())


def token_overlap_score(left: str | None, right: str | None) -> float:
    left_tokens = set(normalize_match_text(left).split())
    right_tokens = set(normalize_match_text(right).split())
    if not left_tokens or not right_tokens:
        return 0.0
    return len(left_tokens & right_tokens) / len(left_tokens | right_tokens)


def semantic_text(text_value: str | None) -> str:
    return " ".join(str(text_value or "").split())


def embed_metric_texts(texts: list[str]) -> dict[str, list[float] | None]:
    global _semantic_embedding_warning_logged
    unique_texts = []
    seen = set()
    for text_value in texts:
        text_value = semantic_text(text_value)
        if not text_value:
            continue
        if text_value not in seen:
            seen.add(text_value)
            unique_texts.append(text_value)
    missing_texts = [text_value for text_value in unique_texts if text_value not in _semantic_embedding_cache]
    if missing_texts:
        try:
            from src.services.embeddings.embedder import embed_texts

            embeddings = embed_texts(missing_texts)
            if len(embeddings) != len(missing_texts):
                raise RuntimeError(f"embedding count mismatch: got {len(embeddings)} for {len(missing_texts)} texts")
            for text_value, embedding in zip(missing_texts, embeddings):
                _semantic_embedding_cache[text_value] = [float(value) for value in embedding]
        except Exception as exc:
            if not _semantic_embedding_warning_logged:
                LOGGER.warning("Semantic metric embeddings unavailable; falling back to token overlap: %s", exc)
                _semantic_embedding_warning_logged = True
            for text_value in missing_texts:
                _semantic_embedding_cache[text_value] = None
    return {text_value: _semantic_embedding_cache.get(text_value) for text_value in unique_texts}


def cosine_similarity(left: list[float] | None, right: list[float] | None) -> float | None:
    if left is None or right is None or len(left) != len(right) or not left:
        return None
    dot = sum(a * b for a, b in zip(left, right))
    left_norm = math.sqrt(sum(a * a for a in left))
    right_norm = math.sqrt(sum(b * b for b in right))
    if left_norm == 0.0 or right_norm == 0.0:
        return None
    return max(0.0, min(1.0, (dot / (left_norm * right_norm) + 1.0) / 2.0))


def semantic_similarity(left: str | None, right: str | None, embeddings: dict[str, list[float] | None] | None = None) -> float:
    left_text = semantic_text(left)
    right_text = semantic_text(right)
    if not left_text or not right_text:
        return 0.0
    embeddings = embeddings or embed_metric_texts([left_text, right_text])
    similarity = cosine_similarity(embeddings.get(left_text), embeddings.get(right_text))
    if similarity is None:
        return token_overlap_score(left_text, right_text)
    return similarity


def binary_field_match(left: Any, right: Any) -> float:
    left_text = normalize_match_text(left)
    right_text = normalize_match_text(right)
    if not left_text and not right_text:
        return 1.0
    if not left_text or not right_text:
        return 0.0
    if left_text == right_text:
        return 1.0
    if left_text in right_text or right_text in left_text:
        return 0.85
    return 1.0 if token_overlap_score(left_text, right_text) >= 0.8 else 0.0


def nullable_exact_match(left: Any, right: Any) -> float:
    left_value = normalize_nullable_string(left)
    right_value = normalize_nullable_string(right)
    if left_value is None and right_value is None:
        return 1.0
    if left_value is None or right_value is None:
        return 0.0
    return 1.0 if normalize_match_text(left_value) == normalize_match_text(right_value) else 0.0


def action_item_text(item: dict[str, Any]) -> str:
    return semantic_text(" ".join([str(item.get("title") or ""), str(item.get("description") or "")]))


def action_owner_match(left: dict[str, Any], right: dict[str, Any]) -> float:
    left_owner = normalize_nullable_string(left.get("assigned_to"))
    right_owner = normalize_nullable_string(right.get("assigned_to"))
    if left_owner is not None or right_owner is not None:
        return binary_field_match(left_owner, right_owner)
    return binary_field_match(left.get("assigned_name"), right.get("assigned_name"))


def max_weight_bipartite_matching(score_matrix: list[list[float]]) -> list[tuple[int, int, float]]:
    """Return one-to-one max-score assignments for a rectangular score matrix."""
    if not score_matrix or not score_matrix[0]:
        return []
    row_count = len(score_matrix)
    col_count = len(score_matrix[0])
    transposed = row_count > col_count
    if transposed:
        matrix = [[score_matrix[row][col] for row in range(row_count)] for col in range(col_count)]
        row_count, col_count = col_count, row_count
    else:
        matrix = score_matrix

    # Hungarian algorithm for min-cost assignment with row_count <= col_count.
    potentials_u = [0.0] * (row_count + 1)
    potentials_v = [0.0] * (col_count + 1)
    matching = [0] * (col_count + 1)
    parent = [0] * (col_count + 1)
    for row in range(1, row_count + 1):
        matching[0] = row
        min_values = [float("inf")] * (col_count + 1)
        used = [False] * (col_count + 1)
        col = 0
        while True:
            used[col] = True
            current_row = matching[col]
            delta = float("inf")
            next_col = 0
            for candidate_col in range(1, col_count + 1):
                if used[candidate_col]:
                    continue
                cost = -matrix[current_row - 1][candidate_col - 1]
                current = cost - potentials_u[current_row] - potentials_v[candidate_col]
                if current < min_values[candidate_col]:
                    min_values[candidate_col] = current
                    parent[candidate_col] = col
                if min_values[candidate_col] < delta:
                    delta = min_values[candidate_col]
                    next_col = candidate_col
            for candidate_col in range(0, col_count + 1):
                if used[candidate_col]:
                    potentials_u[matching[candidate_col]] += delta
                    potentials_v[candidate_col] -= delta
                else:
                    min_values[candidate_col] -= delta
            col = next_col
            if matching[col] == 0:
                break
        while True:
            previous_col = parent[col]
            matching[col] = matching[previous_col]
            col = previous_col
            if col == 0:
                break

    assignments = []
    for col in range(1, col_count + 1):
        if matching[col] == 0:
            continue
        row = matching[col] - 1
        assigned_col = col - 1
        if transposed:
            assignments.append((assigned_col, row, score_matrix[assigned_col][row]))
        else:
            assignments.append((row, assigned_col, score_matrix[row][assigned_col]))
    return assignments


def decision_metrics(predicted: list[dict[str, Any]], gold: list[dict[str, Any]], transcript: str | None) -> dict[str, Any]:
    text_pairs = []
    for pred in predicted:
        for gold_item in gold:
            text_pairs.extend(
                [
                    str(pred.get("decision") or ""),
                    str(gold_item.get("decision") or ""),
                    str(pred.get("source_quote") or ""),
                    str(gold_item.get("source_quote") or ""),
                ]
            )
    embeddings = embed_metric_texts(text_pairs)
    score_matrix = [
        [
            round(
                0.75 * semantic_similarity(pred.get("decision"), gold_item.get("decision"), embeddings)
                + 0.15 * binary_field_match(pred.get("made_by"), gold_item.get("made_by"))
                + 0.10 * semantic_similarity(pred.get("source_quote"), gold_item.get("source_quote"), embeddings),
                6,
            )
            for gold_item in gold
        ]
        for pred in predicted
    ]
    all_assignments = max_weight_bipartite_matching(score_matrix)
    matched_pairs = [(pred_i, gold_i, score) for pred_i, gold_i, score in all_assignments if score > HYBRID_MATCH_THRESHOLD]
    semantic_matches = len(matched_pairs)

    predicted_count = len(predicted)
    gold_count = len(gold)
    precision = semantic_matches / predicted_count if predicted_count else (1.0 if gold_count == 0 else 0.0)
    recall = semantic_matches / gold_count if gold_count else (1.0 if predicted_count == 0 else 0.0)
    f1 = 2 * precision * recall / (precision + recall) if precision + recall else 0.0
    transcript_text = transcript or ""
    return {
        "predicted_decision_count": predicted_count,
        "gold_decision_count": gold_count,
        "exact_source_quote_match_count": sum(
            1 for item in predicted if str(item.get("source_quote") or "").strip() in transcript_text
        ),
        "decisions_empty_when_gold_nonempty": predicted_count == 0 and gold_count > 0,
        "decisions_pred_nonempty_when_gold_empty": predicted_count > 0 and gold_count == 0,
        "rough_semantic_match_count": semantic_matches,
        "hybrid_match_count": semantic_matches,
        "hybrid_match_threshold": HYBRID_MATCH_THRESHOLD,
        "hybrid_mean_matched_score": round(
            sum(score for _, _, score in matched_pairs) / len(matched_pairs), 4
        ) if matched_pairs else 0.0,
        "rough_precision": round(precision, 4),
        "rough_recall": round(recall, 4),
        "rough_f1": round(f1, 4),
        "hybrid_precision": round(precision, 4),
        "hybrid_recall": round(recall, 4),
        "hybrid_f1": round(f1, 4),
    }


def build_decision_prompt(meeting: dict[str, Any], prompt_version: str | None) -> str:
    speakers = json.dumps(meeting.get("speakers") or [], ensure_ascii=False)
    transcript_context = meeting_transcript_context(meeting)
    return f"""\
Extract finalized key decisions from this enterprise meeting transcript.

Output valid JSON only with exactly this schema:
{{
  "decisions": [
    {{
      "decision": "...",
      "made_by": "S01/S02 speaker_id or null",
      "source_quote": "exact substring copied from the transcript",
      "confidence": "high|medium|low"
    }}
  ]
}}

Extraction rules:
- Extract only decisions that were actually agreed or finalized.
- Do not treat suggestions, options, or open questions as decisions.
- If a decision was corrected later, keep the final decision only.
- If no decisions exist, return {{"decisions": []}}.
- Use only the exact field names shown in the schema.
- made_by must be a known speaker_id such as S01 or null.
- source_quote must be an exact substring from the transcript text.
- If uncertain, return an empty decisions list instead of guessing.

Prompt version: {prompt_version or "default"}
Meeting title: {meeting.get("meeting_title") or ""}
Meeting type: {meeting.get("meeting_type") or ""}
Language: {meeting.get("language") or ""}
Speakers JSON: {speakers}

Chunked transcript:
{transcript_context}
"""


def normalize_decisions(value: Any, meeting: dict[str, Any] | None = None) -> list[dict[str, Any]]:
    if not isinstance(value, list):
        return []
    decisions = []
    transcript = meeting.get("full_transcript") if meeting else None
    for item in value:
        if not isinstance(item, dict):
            continue
        source_quote = str(item.get("source_quote") or "").strip()
        if meeting is not None and not source_quote_is_exact(source_quote, transcript):
            continue
        confidence = str(item.get("confidence") or "medium").lower().strip()
        if confidence not in {"high", "medium", "low"}:
            confidence = "medium"
        decisions.append(
            {
                "decision": str(item.get("decision") or "").strip(),
                "made_by": speaker_reference_to_id(item.get("made_by"), meeting) if meeting is not None else normalize_nullable_string(item.get("made_by")),
                "source_quote": source_quote,
                "confidence": confidence,
            }
        )
    return [item for item in decisions if item["decision"]]


def extract_key_decisions(
    meeting: dict[str, Any],
    model_name: str,
    provider: str,
    base_url: str,
    prompt_version: str | None,
) -> dict[str, Any]:
    """Extract finalized meeting decisions and return storage-ready diagnostics."""
    if OpenAI is None:
        return {
            "decisions_pred": [],
            "raw_response": {"decisions": None},
            "parsed_response": {
                "decisions": {"decisions": [], "metrics": decision_metrics([], normalize_gold_decisions(meeting), meeting.get("full_transcript"))}
            },
            "is_valid_json": False,
            "parse_error": "The 'openai' package is required for decision extraction.",
            "latency_ms": 0,
            "error_message": None,
        }

    prompt = build_decision_prompt(meeting, prompt_version)
    started = time.perf_counter()
    raw_text = ""
    usage = None
    success = False
    error_message = None
    try:
        client = OpenAI(base_url=openai_base_url(base_url), api_key=provider, timeout=int(os.getenv("LLM_TIMEOUT", "300")))
        response = client.chat.completions.create(
            model=model_name,
            temperature=0.0,
            max_tokens=900,
            messages=[
                {
                    "role": "system",
                    "content": "You extract only finalized meeting decisions. Return strict JSON only.",
                },
                {"role": "user", "content": prompt},
            ],
        )
        usage = response.usage
        raw_text = (response.choices[0].message.content or "").strip()
        parsed, parse_error = parse_json_response(raw_text)
        decisions = normalize_decisions((parsed or {}).get("decisions") if parsed else [], meeting)
        metrics = decision_metrics(decisions, normalize_gold_decisions(meeting), meeting.get("full_transcript"))
        parsed_response = {"decisions": decisions, "metrics": metrics}
        success = parse_error is None
        return {
            "decisions_pred": decisions,
            "raw_response": {"decisions": raw_text},
            "parsed_response": {"decisions": parsed_response},
            "is_valid_json": parse_error is None,
            "parse_error": parse_error,
            "latency_ms": int((time.perf_counter() - started) * 1000),
            "error_message": None,
            "_llm_prompt": prompt,
            "_llm_output": raw_text,
            "_llm_usage": usage,
        }
    except Exception as exc:
        error_message = str(exc)
        return {
            "decisions_pred": [],
            "raw_response": {"decisions": raw_text},
            "parsed_response": {
                "decisions": {"decisions": [], "metrics": decision_metrics([], normalize_gold_decisions(meeting), meeting.get("full_transcript"))}
            },
            "is_valid_json": False,
            "parse_error": None,
            "latency_ms": int((time.perf_counter() - started) * 1000),
            "error_message": error_message,
            "_llm_prompt": prompt,
            "_llm_output": raw_text,
            "_llm_usage": usage,
        }
    finally:
        log_meeting_decision_event(
            meeting=meeting,
            provider=provider,
            model_name=model_name,
            prompt=prompt,
            output=raw_text,
            usage=usage,
            latency_ms=int((time.perf_counter() - started) * 1000),
            success=success and error_message is None,
            error_message=error_message,
            prompt_version=prompt_version,
        )


def log_meeting_decision_event(
    *,
    meeting: dict[str, Any],
    provider: str,
    model_name: str,
    prompt: str,
    output: str | None,
    usage: Any,
    latency_ms: int,
    success: bool,
    error_message: str | None,
    prompt_version: str | None,
) -> None:
    try:
        from src.observability.llm_usage import log_llm_call

        log_llm_call(
            task_type="meeting_decision_extraction",
            provider=provider,
            model_name=model_name,
            run_id=meeting.get("run_id"),
            language=meeting.get("language"),
            document_id=str(meeting.get("id")),
            minio_key=meeting.get("minio_key"),
            input_text=prompt,
            output_text=output,
            usage=usage,
            latency_ms=latency_ms,
            success=success,
            error_message=error_message,
            metadata={
                "source_run_id": meeting.get("run_id"),
                "meeting_type": meeting.get("meeting_type"),
                "noise_level": meeting.get("noise_level"),
                "prompt_version": prompt_version,
            },
        )
    except Exception:
        LOGGER.debug("Meeting decision LLM usage logging failed", exc_info=True)


def action_item_metrics(predicted: list[dict[str, Any]], gold: list[dict[str, Any]]) -> dict[str, Any]:
    text_pairs = []
    for pred in predicted:
        for gold_item in gold:
            text_pairs.extend(
                [
                    action_item_text(pred),
                    action_item_text(gold_item),
                    str(pred.get("source_quote") or ""),
                    str(gold_item.get("source_quote") or ""),
                ]
            )
    embeddings = embed_metric_texts(text_pairs)
    score_matrix = [
        [
            round(
                0.50 * semantic_similarity(action_item_text(pred), action_item_text(gold_item), embeddings)
                + 0.20 * action_owner_match(pred, gold_item)
                + 0.15 * nullable_exact_match(pred.get("due_date"), gold_item.get("due_date"))
                + 0.10 * binary_field_match(pred.get("priority"), gold_item.get("priority"))
                + 0.05 * semantic_similarity(pred.get("source_quote"), gold_item.get("source_quote"), embeddings),
                6,
            )
            for gold_item in gold
        ]
        for pred in predicted
    ]
    all_assignments = max_weight_bipartite_matching(score_matrix)
    title_matches = [
        (predicted[pred_i], gold[gold_i], score)
        for pred_i, gold_i, score in all_assignments
        if score > HYBRID_MATCH_THRESHOLD
    ]

    predicted_count = len(predicted)
    gold_count = len(gold)
    precision = len(title_matches) / predicted_count if predicted_count else (1.0 if gold_count == 0 else 0.0)
    recall = len(title_matches) / gold_count if gold_count else (1.0 if predicted_count == 0 else 0.0)
    f1 = 2 * precision * recall / (precision + recall) if precision + recall else 0.0

    return {
        "predicted_action_count": predicted_count,
        "gold_action_count": gold_count,
        "owner_exact_match_count": sum(
            1
            for pred, gold_item, _ in title_matches
            if action_owner_match(pred, gold_item) >= 1.0
        ),
        "due_date_exact_match_count": sum(
            1 for pred, gold_item, _ in title_matches if nullable_exact_match(pred.get("due_date"), gold_item.get("due_date")) >= 1.0
        ),
        "priority_exact_match_count": sum(
            1
            for pred, gold_item, _ in title_matches
            if binary_field_match(pred.get("priority"), gold_item.get("priority")) >= 1.0
        ),
        "source_quote_exact_or_substring_match_count": sum(
            1
            for pred, gold_item, _ in title_matches
            if source_quote_matches(pred.get("source_quote"), gold_item.get("source_quote"))
        ),
        "rough_title_match_count": len(title_matches),
        "hybrid_match_count": len(title_matches),
        "hybrid_match_threshold": HYBRID_MATCH_THRESHOLD,
        "hybrid_mean_matched_score": round(
            sum(score for _, _, score in title_matches) / len(title_matches), 4
        ) if title_matches else 0.0,
        "rough_title_precision": round(precision, 4),
        "rough_title_recall": round(recall, 4),
        "rough_title_f1": round(f1, 4),
        "hybrid_precision": round(precision, 4),
        "hybrid_recall": round(recall, 4),
        "hybrid_f1": round(f1, 4),
    }


def source_quote_matches(predicted_quote: str | None, gold_quote: str | None) -> bool:
    predicted = normalize_match_text(predicted_quote)
    gold = normalize_match_text(gold_quote)
    if not predicted or not gold:
        return False
    return predicted in gold or gold in predicted


def build_action_item_prompt(meeting: dict[str, Any], prompt_version: str | None) -> str:
    speakers = json.dumps(meeting.get("speakers") or [], ensure_ascii=False)
    transcript_context = meeting_transcript_context(meeting)
    return f"""\
Extract action items from this enterprise meeting transcript.

Output valid JSON only with exactly this schema:
{{
  "action_items": [
    {{
      "title": "...",
      "description": "...",
      "assigned_to": "S01/S02 speaker_id or null",
      "assigned_name": "speaker name, team name, or null",
      "due_date": "YYYY-MM-DD or null",
      "priority": "low|medium|high",
      "source_quote": "exact substring copied from the transcript"
    }}
  ]
}}

Extraction rules:
- Extract explicit and strongly implied follow-up tasks.
- Do not extract general discussion points.
- Use only the exact field names shown in the schema.
- assigned_to must be a known speaker_id such as S01 or null. Do not return names or team names in assigned_to.
- assigned_name must be the assignee display name, team name, or null.
- If due date is absent, due_date must be null.
- due_date must be YYYY-MM-DD or null.
- If priority is not explicit, infer low/medium/high conservatively.
- If no action items exist, return {{"action_items": []}}.
- source_quote must support the action item and be an exact substring from the transcript text.
- If uncertain, return an empty action_items list instead of guessing.

Prompt version: {prompt_version or "default"}
Meeting title: {meeting.get("meeting_title") or ""}
Meeting type: {meeting.get("meeting_type") or ""}
Language: {meeting.get("language") or ""}
Speakers JSON: {speakers}

Chunked transcript:
{transcript_context}
"""


def normalize_nullable_string(value: Any) -> str | None:
    if value is None:
        return None
    text_value = str(value).strip()
    if not text_value or text_value.lower() in {"null", "none", "n/a", "unknown", "unclear"}:
        return None
    return text_value


def normalize_due_date(value: Any) -> str | None:
    text_value = normalize_nullable_string(value)
    if text_value is None:
        return None
    match = re.search(r"\d{4}-\d{2}-\d{2}", text_value)
    return match.group(0) if match else None


def normalize_gold_decisions(meeting: dict[str, Any]) -> list[dict[str, Any]]:
    decisions = []
    for item in meeting.get("gold_decisions") or []:
        if not isinstance(item, dict):
            continue
        decision = str(item.get("decision") or "").strip()
        if not decision:
            continue
        confidence = str(item.get("confidence") or "medium").lower().strip()
        if confidence not in {"high", "medium", "low"}:
            confidence = "medium"
        decisions.append(
            {
                "decision": decision,
                "made_by": speaker_reference_to_id(item.get("made_by"), meeting),
                "source_quote": str(item.get("source_quote") or "").strip(),
                "confidence": confidence,
            }
        )
    return decisions


def normalize_gold_action_items(meeting: dict[str, Any]) -> list[dict[str, Any]]:
    actions = []
    for item in meeting.get("gold_action_items") or []:
        if not isinstance(item, dict):
            continue
        title = str(item.get("title") or "").strip()
        if not title:
            continue
        assigned_to = speaker_reference_to_id(item.get("assigned_to"), meeting)
        assigned_name = normalize_nullable_string(item.get("assigned_name")) or speaker_display_name(assigned_to, meeting)
        priority = str(item.get("priority") or "medium").lower().strip()
        if priority not in {"low", "medium", "high"}:
            priority = "medium"
        actions.append(
            {
                "title": title,
                "description": str(item.get("description") or "").strip(),
                "assigned_to": assigned_to,
                "assigned_name": assigned_name,
                "due_date": normalize_due_date(item.get("due_date")),
                "priority": priority,
                "source_quote": str(item.get("source_quote") or "").strip(),
            }
        )
    return actions


def normalize_gold_open_questions(meeting: dict[str, Any]) -> list[dict[str, Any]]:
    questions = []
    for item in meeting.get("gold_open_questions") or []:
        if not isinstance(item, dict):
            continue
        question = str(item.get("question") or "").strip()
        if not question:
            continue
        questions.append(
            {
                "question": question,
                "owner": speaker_reference_to_id(item.get("owner"), meeting),
                "source_quote": str(item.get("source_quote") or "").strip(),
            }
        )
    return questions


def normalize_action_items(value: Any, meeting: dict[str, Any] | None = None) -> list[dict[str, Any]]:
    if not isinstance(value, list):
        return []
    actions = []
    transcript = meeting.get("full_transcript") if meeting else None
    for item in value:
        if not isinstance(item, dict):
            continue
        source_quote = str(item.get("source_quote") or "").strip()
        if meeting is not None and not source_quote_is_exact(source_quote, transcript):
            continue
        priority = str(item.get("priority") or "medium").lower().strip()
        if priority not in {"low", "medium", "high"}:
            priority = "medium"
        title = str(item.get("title") or "").strip()
        if not title:
            continue
        assigned_to = speaker_reference_to_id(item.get("assigned_to"), meeting) if meeting is not None else normalize_nullable_string(item.get("assigned_to"))
        assigned_name = normalize_nullable_string(item.get("assigned_name"))
        if meeting is not None and assigned_name is None:
            assigned_name = speaker_display_name(assigned_to, meeting)
        actions.append(
            {
                "title": title,
                "description": str(item.get("description") or "").strip(),
                "assigned_to": assigned_to,
                "assigned_name": assigned_name,
                "due_date": normalize_due_date(item.get("due_date")),
                "priority": priority,
                "source_quote": source_quote,
            }
        )
    return actions


def extract_action_items(
    meeting: dict[str, Any],
    model_name: str,
    provider: str,
    base_url: str,
    prompt_version: str | None,
) -> dict[str, Any]:
    """Extract meeting action items and return storage-ready diagnostics."""
    if OpenAI is None:
        return {
            "action_items_pred": [],
            "raw_response": {"action_items": None},
            "parsed_response": {
                "action_items": {"action_items": [], "metrics": action_item_metrics([], normalize_gold_action_items(meeting))}
            },
            "is_valid_json": False,
            "parse_error": "The 'openai' package is required for action item extraction.",
            "latency_ms": 0,
            "error_message": None,
        }

    prompt = build_action_item_prompt(meeting, prompt_version)
    started = time.perf_counter()
    raw_text = ""
    usage = None
    success = False
    error_message = None
    try:
        client = OpenAI(base_url=openai_base_url(base_url), api_key=provider, timeout=int(os.getenv("LLM_TIMEOUT", "300")))
        response = client.chat.completions.create(
            model=model_name,
            temperature=0.0,
            max_tokens=1200,
            messages=[
                {
                    "role": "system",
                    "content": "You extract grounded meeting action items. Return strict JSON only.",
                },
                {"role": "user", "content": prompt},
            ],
        )
        usage = response.usage
        raw_text = (response.choices[0].message.content or "").strip()
        parsed, parse_error = parse_json_response(raw_text)
        actions = normalize_action_items((parsed or {}).get("action_items") if parsed else [], meeting)
        metrics = action_item_metrics(actions, normalize_gold_action_items(meeting))
        parsed_response = {"action_items": actions, "metrics": metrics}
        success = parse_error is None
        return {
            "action_items_pred": actions,
            "raw_response": {"action_items": raw_text},
            "parsed_response": {"action_items": parsed_response},
            "is_valid_json": parse_error is None,
            "parse_error": parse_error,
            "latency_ms": int((time.perf_counter() - started) * 1000),
            "error_message": None,
            "_llm_prompt": prompt,
            "_llm_output": raw_text,
            "_llm_usage": usage,
        }
    except Exception as exc:
        error_message = str(exc)
        return {
            "action_items_pred": [],
            "raw_response": {"action_items": raw_text},
            "parsed_response": {
                "action_items": {"action_items": [], "metrics": action_item_metrics([], normalize_gold_action_items(meeting))}
            },
            "is_valid_json": False,
            "parse_error": None,
            "latency_ms": int((time.perf_counter() - started) * 1000),
            "error_message": error_message,
            "_llm_prompt": prompt,
            "_llm_output": raw_text,
            "_llm_usage": usage,
        }
    finally:
        log_meeting_action_item_event(
            meeting=meeting,
            provider=provider,
            model_name=model_name,
            prompt=prompt,
            output=raw_text,
            usage=usage,
            latency_ms=int((time.perf_counter() - started) * 1000),
            success=success and error_message is None,
            error_message=error_message,
            prompt_version=prompt_version,
        )


def log_meeting_action_item_event(
    *,
    meeting: dict[str, Any],
    provider: str,
    model_name: str,
    prompt: str,
    output: str | None,
    usage: Any,
    latency_ms: int,
    success: bool,
    error_message: str | None,
    prompt_version: str | None,
) -> None:
    try:
        from src.observability.llm_usage import log_llm_call

        log_llm_call(
            task_type="meeting_action_item_extraction",
            provider=provider,
            model_name=model_name,
            run_id=meeting.get("run_id"),
            language=meeting.get("language"),
            document_id=str(meeting.get("id")),
            minio_key=meeting.get("minio_key"),
            input_text=prompt,
            output_text=output,
            usage=usage,
            latency_ms=latency_ms,
            success=success,
            error_message=error_message,
            metadata={
                "source_run_id": meeting.get("run_id"),
                "meeting_type": meeting.get("meeting_type"),
                "noise_level": meeting.get("noise_level"),
                "prompt_version": prompt_version,
            },
        )
    except Exception:
        LOGGER.debug("Meeting action item LLM usage logging failed", exc_info=True)


def open_question_metrics(predicted: list[dict[str, Any]], gold: list[dict[str, Any]]) -> dict[str, Any]:
    text_pairs = []
    for pred in predicted:
        for gold_item in gold:
            text_pairs.extend(
                [
                    str(pred.get("question") or ""),
                    str(gold_item.get("question") or ""),
                    str(pred.get("source_quote") or ""),
                    str(gold_item.get("source_quote") or ""),
                ]
            )
    embeddings = embed_metric_texts(text_pairs)
    score_matrix = [
        [
            round(
                0.80 * semantic_similarity(pred.get("question"), gold_item.get("question"), embeddings)
                + 0.10 * binary_field_match(pred.get("owner"), gold_item.get("owner"))
                + 0.10 * semantic_similarity(pred.get("source_quote"), gold_item.get("source_quote"), embeddings),
                6,
            )
            for gold_item in gold
        ]
        for pred in predicted
    ]
    all_assignments = max_weight_bipartite_matching(score_matrix)
    question_matches = [
        (predicted[pred_i], gold[gold_i], score)
        for pred_i, gold_i, score in all_assignments
        if score > HYBRID_MATCH_THRESHOLD
    ]

    predicted_count = len(predicted)
    gold_count = len(gold)
    precision = len(question_matches) / predicted_count if predicted_count else (1.0 if gold_count == 0 else 0.0)
    recall = len(question_matches) / gold_count if gold_count else (1.0 if predicted_count == 0 else 0.0)
    f1 = 2 * precision * recall / (precision + recall) if precision + recall else 0.0

    return {
        "predicted_open_question_count": predicted_count,
        "gold_open_question_count": gold_count,
        "owner_exact_match_count": sum(
            1
            for pred, gold_item, _ in question_matches
            if binary_field_match(pred.get("owner"), gold_item.get("owner")) >= 1.0
        ),
        "source_quote_match_count": sum(
            1
            for pred, gold_item, _ in question_matches
            if source_quote_matches(pred.get("source_quote"), gold_item.get("source_quote"))
        ),
        "rough_question_match_count": len(question_matches),
        "hybrid_match_count": len(question_matches),
        "hybrid_match_threshold": HYBRID_MATCH_THRESHOLD,
        "hybrid_mean_matched_score": round(
            sum(score for _, _, score in question_matches) / len(question_matches), 4
        ) if question_matches else 0.0,
        "rough_question_precision": round(precision, 4),
        "rough_question_recall": round(recall, 4),
        "rough_question_f1": round(f1, 4),
        "hybrid_precision": round(precision, 4),
        "hybrid_recall": round(recall, 4),
        "hybrid_f1": round(f1, 4),
    }


def build_open_question_prompt(meeting: dict[str, Any], prompt_version: str | None) -> str:
    speakers = json.dumps(meeting.get("speakers") or [], ensure_ascii=False)
    transcript_context = meeting_transcript_context(meeting)
    return f"""\
Extract unresolved open questions from this enterprise meeting transcript.

Output valid JSON only with exactly this schema:
{{
  "open_questions": [
    {{
      "question": "...",
      "owner": "S01/S02 speaker_id or null",
      "source_quote": "exact substring copied from the transcript"
    }}
  ]
}}

Extraction rules:
- Extract unresolved questions only.
- Do not include questions answered later in the transcript.
- Do not include rhetorical questions.
- Use only the exact field names shown in the schema.
- owner must be a known speaker_id such as S01 or null. Do not return names or team names in owner.
- If no open questions exist, return {{"open_questions": []}}.
- source_quote must support the open question and be an exact substring from the transcript text.
- If uncertain, return an empty open_questions list instead of guessing.

Prompt version: {prompt_version or "default"}
Meeting title: {meeting.get("meeting_title") or ""}
Meeting type: {meeting.get("meeting_type") or ""}
Language: {meeting.get("language") or ""}
Speakers JSON: {speakers}

Chunked transcript:
{transcript_context}
"""


def normalize_open_questions(value: Any, meeting: dict[str, Any] | None = None) -> list[dict[str, Any]]:
    if not isinstance(value, list):
        return []
    questions = []
    transcript = meeting.get("full_transcript") if meeting else None
    for item in value:
        if not isinstance(item, dict):
            continue
        source_quote = str(item.get("source_quote") or "").strip()
        if meeting is not None and not source_quote_is_exact(source_quote, transcript):
            continue
        question = str(item.get("question") or "").strip()
        if not question:
            continue
        questions.append(
            {
                "question": question,
                "owner": speaker_reference_to_id(item.get("owner"), meeting) if meeting is not None else normalize_nullable_string(item.get("owner")),
                "source_quote": source_quote,
            }
        )
    return questions


def extract_open_questions(
    meeting: dict[str, Any],
    model_name: str,
    provider: str,
    base_url: str,
    prompt_version: str | None,
) -> dict[str, Any]:
    """Extract unresolved open questions and return storage-ready diagnostics."""
    if OpenAI is None:
        return {
            "open_questions_pred": [],
            "raw_response": {"open_questions": None},
            "parsed_response": {
                "open_questions": {"open_questions": [], "metrics": open_question_metrics([], normalize_gold_open_questions(meeting))}
            },
            "is_valid_json": False,
            "parse_error": "The 'openai' package is required for open question extraction.",
            "latency_ms": 0,
            "error_message": None,
        }

    prompt = build_open_question_prompt(meeting, prompt_version)
    started = time.perf_counter()
    raw_text = ""
    usage = None
    success = False
    error_message = None
    try:
        client = OpenAI(base_url=openai_base_url(base_url), api_key=provider, timeout=int(os.getenv("LLM_TIMEOUT", "300")))
        response = client.chat.completions.create(
            model=model_name,
            temperature=0.0,
            max_tokens=900,
            messages=[
                {
                    "role": "system",
                    "content": "You extract only unresolved meeting questions. Return strict JSON only.",
                },
                {"role": "user", "content": prompt},
            ],
        )
        usage = response.usage
        raw_text = (response.choices[0].message.content or "").strip()
        parsed, parse_error = parse_json_response(raw_text)
        questions = normalize_open_questions((parsed or {}).get("open_questions") if parsed else [], meeting)
        metrics = open_question_metrics(questions, normalize_gold_open_questions(meeting))
        parsed_response = {"open_questions": questions, "metrics": metrics}
        success = parse_error is None
        return {
            "open_questions_pred": questions,
            "raw_response": {"open_questions": raw_text},
            "parsed_response": {"open_questions": parsed_response},
            "is_valid_json": parse_error is None,
            "parse_error": parse_error,
            "latency_ms": int((time.perf_counter() - started) * 1000),
            "error_message": None,
            "_llm_prompt": prompt,
            "_llm_output": raw_text,
            "_llm_usage": usage,
        }
    except Exception as exc:
        error_message = str(exc)
        return {
            "open_questions_pred": [],
            "raw_response": {"open_questions": raw_text},
            "parsed_response": {
                "open_questions": {"open_questions": [], "metrics": open_question_metrics([], normalize_gold_open_questions(meeting))}
            },
            "is_valid_json": False,
            "parse_error": None,
            "latency_ms": int((time.perf_counter() - started) * 1000),
            "error_message": error_message,
            "_llm_prompt": prompt,
            "_llm_output": raw_text,
            "_llm_usage": usage,
        }
    finally:
        log_meeting_open_question_event(
            meeting=meeting,
            provider=provider,
            model_name=model_name,
            prompt=prompt,
            output=raw_text,
            usage=usage,
            latency_ms=int((time.perf_counter() - started) * 1000),
            success=success and error_message is None,
            error_message=error_message,
            prompt_version=prompt_version,
        )


def log_meeting_open_question_event(
    *,
    meeting: dict[str, Any],
    provider: str,
    model_name: str,
    prompt: str,
    output: str | None,
    usage: Any,
    latency_ms: int,
    success: bool,
    error_message: str | None,
    prompt_version: str | None,
) -> None:
    try:
        from src.observability.llm_usage import log_llm_call

        log_llm_call(
            task_type="meeting_open_question_extraction",
            provider=provider,
            model_name=model_name,
            run_id=meeting.get("run_id"),
            language=meeting.get("language"),
            document_id=str(meeting.get("id")),
            minio_key=meeting.get("minio_key"),
            input_text=prompt,
            output_text=output,
            usage=usage,
            latency_ms=latency_ms,
            success=success,
            error_message=error_message,
            metadata={
                "source_run_id": meeting.get("run_id"),
                "meeting_type": meeting.get("meeting_type"),
                "noise_level": meeting.get("noise_level"),
                "prompt_version": prompt_version,
            },
        )
    except Exception:
        LOGGER.debug("Meeting open question LLM usage logging failed", exc_info=True)


def known_speaker_maps(meeting: dict[str, Any]) -> tuple[set[str], set[str]]:
    speakers = meeting.get("speakers") or []
    ids = {str(speaker.get("speaker_id")) for speaker in speakers if isinstance(speaker, dict) and speaker.get("speaker_id")}
    names = {
        normalize_match_text(str(speaker.get("display_name") or ""))
        for speaker in speakers
        if isinstance(speaker, dict) and speaker.get("display_name")
    }
    return ids, names


def speaker_id_is_valid(value: Any, known_ids: set[str]) -> bool:
    return value is None or str(value) in known_ids


def owner_matches(gold_owner: Any, predicted_owner: Any) -> bool:
    gold_text = normalize_match_text(gold_owner)
    pred_text = normalize_match_text(predicted_owner)
    if not gold_text or not pred_text:
        return False
    return gold_text == pred_text or gold_text in pred_text or pred_text in gold_text


def speaker_attribution_metrics(attribution: dict[str, Any], meeting: dict[str, Any]) -> dict[str, Any]:
    known_ids, known_names = known_speaker_maps(meeting)
    decision_owners = attribution.get("decision_owners") or []
    action_owners = attribution.get("action_owners") or []
    question_owners = attribution.get("question_owners") or []

    speaker_id_values = []
    invented_speaker_count = 0
    for item, id_key, name_key in [
        *[(item, "speaker_id", "speaker_name") for item in decision_owners],
        *[(item, "assigned_speaker_id", "assigned_name") for item in action_owners],
        *[(item, "owner_speaker_id", "owner_name") for item in question_owners],
    ]:
        speaker_id = item.get(id_key)
        speaker_name = item.get(name_key)
        if speaker_id is not None:
            speaker_id_values.append(speaker_id)
            if str(speaker_id) not in known_ids:
                invented_speaker_count += 1
        if speaker_name is not None and normalize_match_text(speaker_name) not in known_names:
            # Team names are allowed only when the speaker id is null.
            if speaker_id is not None:
                invented_speaker_count += 1

    valid_count = sum(1 for value in speaker_id_values if speaker_id_is_valid(value, known_ids))
    valid_speaker_id_rate = valid_count / len(speaker_id_values) if speaker_id_values else 1.0

    return {
        "valid_speaker_id_rate": round(valid_speaker_id_rate, 4),
        "invented_speaker_count": invented_speaker_count,
        "owner_match_against_gold_action_items": count_owner_matches(
            action_owners,
            normalize_gold_action_items(meeting),
            pred_text_key="assigned_speaker_id",
            gold_text_key="assigned_to",
            pred_item_key="item_text",
            gold_item_key="title",
        ),
        "made_by_match_against_gold_decisions": count_owner_matches(
            decision_owners,
            normalize_gold_decisions(meeting),
            pred_text_key="speaker_id",
            gold_text_key="made_by",
            pred_item_key="item_text",
            gold_item_key="decision",
        ),
        "question_owner_match_against_gold_open_questions": count_owner_matches(
            question_owners,
            normalize_gold_open_questions(meeting),
            pred_text_key="owner_speaker_id",
            gold_text_key="owner",
            pred_item_key="question",
            gold_item_key="question",
        ),
    }


def count_owner_matches(
    predicted: list[dict[str, Any]],
    gold: list[dict[str, Any]],
    *,
    pred_text_key: str,
    gold_text_key: str,
    pred_item_key: str,
    gold_item_key: str,
) -> int:
    matched_gold_indexes: set[int] = set()
    count = 0
    for pred in predicted:
        pred_owner = pred.get(pred_text_key)
        if not normalize_match_text(pred_owner):
            continue
        best_index = None
        best_score = 0.0
        for index, gold_item in enumerate(gold):
            if index in matched_gold_indexes or not normalize_match_text(gold_item.get(gold_text_key)):
                continue
            score = token_overlap_score(str(pred.get(pred_item_key) or ""), str(gold_item.get(gold_item_key) or ""))
            if score > best_score:
                best_index = index
                best_score = score
        if best_index is not None and best_score >= 0.4 and owner_matches(gold[best_index].get(gold_text_key), pred_owner):
            matched_gold_indexes.add(best_index)
            count += 1
    return count


def build_speaker_attribution_prompt(meeting: dict[str, Any], prompt_version: str | None) -> str:
    speakers = json.dumps(meeting.get("speakers") or [], ensure_ascii=False)
    transcript_context = meeting_transcript_context(meeting)
    return f"""\
Extract speaker attribution for decisions, action items, and open questions from this meeting.

Output valid JSON only with exactly this schema:
{{
  "speaker_attribution": {{
    "decision_owners": [
      {{
        "item_text": "...",
        "speaker_id": "S01 or null",
        "speaker_name": "... or null",
        "source_quote": "..."
      }}
    ],
    "action_owners": [
      {{
        "item_text": "...",
        "assigned_speaker_id": "S01 or null",
        "assigned_name": "... or null",
        "source_quote": "..."
      }}
    ],
    "question_owners": [
      {{
        "question": "...",
        "owner_speaker_id": "S01 or null",
        "owner_name": "... or null",
        "source_quote": "..."
      }}
    ]
  }}
}}

Rules:
- Use only known speakers where possible.
- If the owner is a team or unclear, use null speaker_id and preserve owner text.
- Do not invent speaker identities.
- source_quote must be an exact substring from the transcript text.
- If uncertain, return empty owner arrays instead of guessing.

Prompt version: {prompt_version or "default"}
Meeting title: {meeting.get("meeting_title") or ""}
Meeting type: {meeting.get("meeting_type") or ""}
Language: {meeting.get("language") or ""}
Known speakers JSON: {speakers}

Chunked transcript:
{transcript_context}
"""


def normalize_speaker_attribution(value: Any, meeting: dict[str, Any]) -> dict[str, list[dict[str, Any]]]:
    known_ids, known_names = known_speaker_maps(meeting)
    if not isinstance(value, dict):
        value = {}
    transcript = meeting.get("full_transcript")
    return {
        "decision_owners": [
            normalized
            for item in value.get("decision_owners") or []
            if isinstance(item, dict)
            for normalized in [normalize_decision_owner(item, known_ids, known_names)]
            if source_quote_is_exact(normalized.get("source_quote"), transcript)
        ],
        "action_owners": [
            normalized
            for item in value.get("action_owners") or []
            if isinstance(item, dict)
            for normalized in [normalize_action_owner(item, known_ids, known_names)]
            if source_quote_is_exact(normalized.get("source_quote"), transcript)
        ],
        "question_owners": [
            normalized
            for item in value.get("question_owners") or []
            if isinstance(item, dict)
            for normalized in [normalize_question_owner(item, known_ids, known_names)]
            if source_quote_is_exact(normalized.get("source_quote"), transcript)
        ],
    }


def normalize_known_speaker_id(value: Any, known_ids: set[str]) -> str | None:
    text_value = normalize_nullable_string(value)
    if text_value is None:
        return None
    return text_value if text_value in known_ids else text_value


def normalize_speaker_name(value: Any, speaker_id: str | None, known_names: set[str]) -> str | None:
    text_value = normalize_nullable_string(value)
    if speaker_id is None:
        return text_value
    if text_value is None:
        return None
    return text_value


def normalize_decision_owner(item: dict[str, Any], known_ids: set[str], known_names: set[str]) -> dict[str, Any]:
    speaker_id = normalize_known_speaker_id(item.get("speaker_id"), known_ids)
    return {
        "item_text": str(item.get("item_text") or "").strip(),
        "speaker_id": speaker_id,
        "speaker_name": normalize_speaker_name(item.get("speaker_name"), speaker_id if speaker_id in known_ids else None, known_names),
        "source_quote": str(item.get("source_quote") or "").strip(),
    }


def normalize_action_owner(item: dict[str, Any], known_ids: set[str], known_names: set[str]) -> dict[str, Any]:
    speaker_id = normalize_known_speaker_id(item.get("assigned_speaker_id"), known_ids)
    return {
        "item_text": str(item.get("item_text") or "").strip(),
        "assigned_speaker_id": speaker_id,
        "assigned_name": normalize_speaker_name(item.get("assigned_name"), speaker_id if speaker_id in known_ids else None, known_names),
        "source_quote": str(item.get("source_quote") or "").strip(),
    }


def normalize_question_owner(item: dict[str, Any], known_ids: set[str], known_names: set[str]) -> dict[str, Any]:
    speaker_id = normalize_known_speaker_id(item.get("owner_speaker_id"), known_ids)
    return {
        "question": str(item.get("question") or "").strip(),
        "owner_speaker_id": speaker_id,
        "owner_name": normalize_speaker_name(item.get("owner_name"), speaker_id if speaker_id in known_ids else None, known_names),
        "source_quote": str(item.get("source_quote") or "").strip(),
    }


def extract_speaker_attribution(
    meeting: dict[str, Any],
    model_name: str,
    provider: str,
    base_url: str,
    prompt_version: str | None,
) -> dict[str, Any]:
    """Extract speaker ownership attribution and return storage-ready diagnostics."""
    empty = {"decision_owners": [], "action_owners": [], "question_owners": []}
    if OpenAI is None:
        return {
            "speaker_attribution_pred": empty,
            "raw_response": {"speaker_attribution": None},
            "parsed_response": {
                "speaker_attribution": {"speaker_attribution": empty, "metrics": speaker_attribution_metrics(empty, meeting)}
            },
            "is_valid_json": False,
            "parse_error": "The 'openai' package is required for speaker attribution.",
            "latency_ms": 0,
            "error_message": None,
        }

    prompt = build_speaker_attribution_prompt(meeting, prompt_version)
    started = time.perf_counter()
    raw_text = ""
    usage = None
    success = False
    error_message = None
    try:
        client = OpenAI(base_url=openai_base_url(base_url), api_key=provider, timeout=int(os.getenv("LLM_TIMEOUT", "300")))
        response = client.chat.completions.create(
            model=model_name,
            temperature=0.0,
            max_tokens=1400,
            messages=[
                {
                    "role": "system",
                    "content": "You extract speaker ownership using only known speakers. Return strict JSON only.",
                },
                {"role": "user", "content": prompt},
            ],
        )
        usage = response.usage
        raw_text = (response.choices[0].message.content or "").strip()
        parsed, parse_error = parse_json_response(raw_text)
        attribution = normalize_speaker_attribution((parsed or {}).get("speaker_attribution"), meeting)
        metrics = speaker_attribution_metrics(attribution, meeting)
        parsed_response = {"speaker_attribution": attribution, "metrics": metrics}
        success = parse_error is None
        return {
            "speaker_attribution_pred": attribution,
            "raw_response": {"speaker_attribution": raw_text},
            "parsed_response": {"speaker_attribution": parsed_response},
            "is_valid_json": parse_error is None,
            "parse_error": parse_error,
            "latency_ms": int((time.perf_counter() - started) * 1000),
            "error_message": None,
            "_llm_prompt": prompt,
            "_llm_output": raw_text,
            "_llm_usage": usage,
        }
    except Exception as exc:
        error_message = str(exc)
        return {
            "speaker_attribution_pred": empty,
            "raw_response": {"speaker_attribution": raw_text},
            "parsed_response": {
                "speaker_attribution": {"speaker_attribution": empty, "metrics": speaker_attribution_metrics(empty, meeting)}
            },
            "is_valid_json": False,
            "parse_error": None,
            "latency_ms": int((time.perf_counter() - started) * 1000),
            "error_message": error_message,
            "_llm_prompt": prompt,
            "_llm_output": raw_text,
            "_llm_usage": usage,
        }
    finally:
        log_meeting_speaker_attribution_event(
            meeting=meeting,
            provider=provider,
            model_name=model_name,
            prompt=prompt,
            output=raw_text,
            usage=usage,
            latency_ms=int((time.perf_counter() - started) * 1000),
            success=success and error_message is None,
            error_message=error_message,
            prompt_version=prompt_version,
        )


def log_meeting_speaker_attribution_event(
    *,
    meeting: dict[str, Any],
    provider: str,
    model_name: str,
    prompt: str,
    output: str | None,
    usage: Any,
    latency_ms: int,
    success: bool,
    error_message: str | None,
    prompt_version: str | None,
) -> None:
    try:
        from src.observability.llm_usage import log_llm_call

        log_llm_call(
            task_type="meeting_speaker_attribution",
            provider=provider,
            model_name=model_name,
            run_id=meeting.get("run_id"),
            language=meeting.get("language"),
            document_id=str(meeting.get("id")),
            minio_key=meeting.get("minio_key"),
            input_text=prompt,
            output_text=output,
            usage=usage,
            latency_ms=latency_ms,
            success=success,
            error_message=error_message,
            metadata={
                "source_run_id": meeting.get("run_id"),
                "meeting_type": meeting.get("meeting_type"),
                "noise_level": meeting.get("noise_level"),
                "prompt_version": prompt_version,
            },
        )
    except Exception:
        LOGGER.debug("Meeting speaker attribution LLM usage logging failed", exc_info=True)


def build_bundle_prompt(meeting: dict[str, Any], prompt_version: str | None) -> str:
    speakers = json.dumps(meeting.get("speakers") or [], ensure_ascii=False)
    transcript_context = meeting_transcript_context(meeting)
    return f"""\
Extract Meeting Intelligence outputs from this enterprise meeting in one pass.

Output valid JSON only with exactly this schema:
{{
  "summary": "4-6 sentence English summary",
  "key_topics": ["..."],
  "decisions": [
    {{
      "decision": "...",
      "made_by": "S01/S02 speaker_id or null",
      "source_quote": "exact substring copied from the transcript",
      "confidence": "high|medium|low"
    }}
  ],
  "action_items": [
    {{
      "title": "...",
      "description": "...",
      "assigned_to": "S01/S02 speaker_id or null",
      "assigned_name": "speaker name, team name, or null",
      "due_date": "YYYY-MM-DD or null",
      "priority": "low|medium|high",
      "source_quote": "exact substring copied from the transcript"
    }}
  ],
  "open_questions": [
    {{
      "question": "...",
      "owner": "S01/S02 speaker_id or null",
      "source_quote": "exact substring copied from the transcript"
    }}
  ],
  "speaker_attribution": {{
    "decision_owners": [
      {{"item_text": "...", "speaker_id": "S01 or null", "speaker_name": "... or null", "source_quote": "..."}}
    ],
    "action_owners": [
      {{"item_text": "...", "assigned_speaker_id": "S01 or null", "assigned_name": "... or null", "source_quote": "..."}}
    ],
    "question_owners": [
      {{"question": "...", "owner_speaker_id": "S01 or null", "owner_name": "... or null", "source_quote": "..."}}
    ]
  }},
  "limitations": ["any uncertainty or missing info"]
}}

Rules:
- Always write summary in English, even if the transcript is Arabic or mixed.
- Do not invent facts or speaker identities.
- Extract only finalized decisions. If corrected later, keep the final decision only.
- Extract explicit or strongly implied action items only.
- Extract unresolved open questions only; omit questions answered later and rhetorical questions.
- Use only the exact field names shown in the schema.
- made_by, assigned_to, and owner must be known speaker_id values such as S01 or null.
- assigned_name must be the assignee display name, team name, or null.
- due_date must be YYYY-MM-DD or null.
- If no items exist for a category, return an empty array for that category.
- source_quote values must be exact substrings from the transcript text.
- If uncertain, return empty arrays for the uncertain extraction categories instead of guessing.

Prompt version: {prompt_version or "default"}
Meeting title: {meeting.get("meeting_title") or ""}
Meeting type: {meeting.get("meeting_type") or ""}
Language: {meeting.get("language") or ""}
Known speakers JSON: {speakers}

Chunked transcript:
{transcript_context}
"""


def extract_meeting_intelligence_bundle(
    meeting: dict[str, Any],
    model_name: str,
    provider: str,
    base_url: str,
    prompt_version: str | None,
) -> dict[str, Any]:
    """Extract all Meeting Intelligence outputs in one LLM call."""
    empty_attribution = {"decision_owners": [], "action_owners": [], "question_owners": []}
    if OpenAI is None:
        return {
            "summary_pred": None,
            "decisions_pred": [],
            "action_items_pred": [],
            "open_questions_pred": [],
            "speaker_attribution_pred": empty_attribution,
            "raw_response": {"bundle": None},
            "parsed_response": build_bundle_parsed_response({}, meeting),
            "is_valid_json": False,
            "parse_error": "The 'openai' package is required for combined extraction.",
            "latency_ms": 0,
            "error_message": None,
        }

    prompt = build_bundle_prompt(meeting, prompt_version)
    started = time.perf_counter()
    raw_text = ""
    usage = None
    success = False
    error_message = None
    try:
        client = OpenAI(base_url=openai_base_url(base_url), api_key=provider, timeout=int(os.getenv("LLM_TIMEOUT", "300")))
        response = client.chat.completions.create(
            model=model_name,
            temperature=0.0,
            max_tokens=2600,
            messages=[
                {
                    "role": "system",
                    "content": "You extract meeting intelligence fields from transcripts. Return strict JSON only.",
                },
                {"role": "user", "content": prompt},
            ],
        )
        usage = response.usage
        raw_text = (response.choices[0].message.content or "").strip()
        parsed, parse_error = parse_json_response(raw_text)
        normalized = normalize_bundle_response(parsed or {}, meeting)
        success = parse_error is None
        return {
            **normalized,
            "raw_response": {"bundle": raw_text},
            "parsed_response": build_bundle_parsed_response(normalized, meeting),
            "is_valid_json": parse_error is None,
            "parse_error": parse_error,
            "latency_ms": int((time.perf_counter() - started) * 1000),
            "error_message": None,
        }
    except Exception as exc:
        error_message = str(exc)
        normalized = normalize_bundle_response({}, meeting)
        return {
            **normalized,
            "raw_response": {"bundle": raw_text},
            "parsed_response": build_bundle_parsed_response(normalized, meeting),
            "is_valid_json": False,
            "parse_error": None,
            "latency_ms": int((time.perf_counter() - started) * 1000),
            "error_message": error_message,
        }
    finally:
        log_meeting_bundle_event(
            meeting=meeting,
            provider=provider,
            model_name=model_name,
            prompt=prompt,
            output=raw_text,
            usage=usage,
            latency_ms=int((time.perf_counter() - started) * 1000),
            success=success and error_message is None,
            error_message=error_message,
            prompt_version=prompt_version,
        )


def normalize_bundle_response(parsed: dict[str, Any], meeting: dict[str, Any]) -> dict[str, Any]:
    summary = str(parsed.get("summary") or "").strip() or None
    return {
        "summary_pred": summary,
        "decisions_pred": normalize_decisions(parsed.get("decisions"), meeting),
        "action_items_pred": normalize_action_items(parsed.get("action_items"), meeting),
        "open_questions_pred": normalize_open_questions(parsed.get("open_questions"), meeting),
        "speaker_attribution_pred": normalize_speaker_attribution(parsed.get("speaker_attribution"), meeting),
        "key_topics": parsed.get("key_topics") if isinstance(parsed.get("key_topics"), list) else [],
        "limitations": parsed.get("limitations") if isinstance(parsed.get("limitations"), list) else [],
    }


def build_bundle_parsed_response(bundle: dict[str, Any], meeting: dict[str, Any]) -> dict[str, Any]:
    summary = bundle.get("summary_pred")
    decisions = bundle.get("decisions_pred") or []
    actions = bundle.get("action_items_pred") or []
    questions = bundle.get("open_questions_pred") or []
    attribution = bundle.get("speaker_attribution_pred") or {
        "decision_owners": [],
        "action_owners": [],
        "question_owners": [],
    }
    return {
        "summary": {
            "summary": summary,
            "key_topics": bundle.get("key_topics") or [],
            "limitations": bundle.get("limitations") or [],
            "metrics": summary_metrics(summary),
        },
        "decisions": {
            "decisions": decisions,
            "metrics": decision_metrics(decisions, normalize_gold_decisions(meeting), meeting.get("full_transcript")),
        },
        "action_items": {
            "action_items": actions,
            "metrics": action_item_metrics(actions, normalize_gold_action_items(meeting)),
        },
        "open_questions": {
            "open_questions": questions,
            "metrics": open_question_metrics(questions, normalize_gold_open_questions(meeting)),
        },
        "speaker_attribution": {
            "speaker_attribution": attribution,
            "metrics": speaker_attribution_metrics(attribution, meeting),
        },
    }


def log_meeting_bundle_event(
    *,
    meeting: dict[str, Any],
    provider: str,
    model_name: str,
    prompt: str,
    output: str | None,
    usage: Any,
    latency_ms: int,
    success: bool,
    error_message: str | None,
    prompt_version: str | None,
) -> None:
    try:
        from src.observability.llm_usage import log_llm_call

        log_llm_call(
            task_type="meeting_intelligence_bundle",
            provider=provider,
            model_name=model_name,
            run_id=meeting.get("run_id"),
            language=meeting.get("language"),
            document_id=str(meeting.get("id")),
            minio_key=meeting.get("minio_key"),
            input_text=prompt,
            output_text=output,
            usage=usage,
            latency_ms=latency_ms,
            success=success,
            error_message=error_message,
            metadata={
                "source_run_id": meeting.get("run_id"),
                "meeting_type": meeting.get("meeting_type"),
                "noise_level": meeting.get("noise_level"),
                "prompt_version": prompt_version,
                "combined_extraction": True,
            },
        )
    except Exception:
        LOGGER.debug("Meeting bundle LLM usage logging failed", exc_info=True)


def run_placeholder_task(task: str, meeting: dict[str, Any], args: argparse.Namespace) -> tuple[Any, dict[str, Any]]:
    """Placeholder for later LLM/task-specific evaluation calls."""
    return None, {
        "task": task,
        "status": "placeholder",
        "message": "Task implementation is intentionally deferred.",
        "meeting_id": str(meeting.get("id")),
        "model_name": args.model,
        "provider": args.provider,
    }


def evaluate_meeting(meeting: dict[str, Any], tasks: list[str], args: argparse.Namespace) -> dict[str, Any]:
    if args.combined_extraction:
        return extract_meeting_intelligence_bundle(
            meeting,
            model_name=args.model,
            provider=args.provider,
            base_url=args.base_url,
            prompt_version=args.prompt_version,
        )

    started = time.perf_counter()
    raw_by_task: dict[str, Any] = {}
    parsed_by_task: dict[str, Any] = {}
    parse_errors: list[str] = []
    error_messages: list[str] = []
    predictions = {
        "summary_pred": None,
        "decisions_pred": None,
        "action_items_pred": None,
        "open_questions_pred": None,
        "speaker_attribution_pred": None,
    }
    task_to_column = {
        "summary": "summary_pred",
        "decisions": "decisions_pred",
        "action_items": "action_items_pred",
        "open_questions": "open_questions_pred",
        "speaker_attribution": "speaker_attribution_pred",
    }
    for task in tasks:
        if task == "summary":
            summary_result = generate_meeting_summary(
                meeting,
                model_name=args.model,
                provider=args.provider,
                base_url=args.base_url,
                prompt_version=args.prompt_version,
            )
            predictions["summary_pred"] = summary_result.get("summary_pred")
            raw_by_task["summary"] = summary_result.get("raw_response", {}).get("summary")
            parsed_by_task["summary"] = summary_result.get("parsed_response", {}).get("summary")
            if summary_result.get("parse_error"):
                parse_errors.append(f"summary: {summary_result['parse_error']}")
            if summary_result.get("error_message"):
                error_messages.append(f"summary: {summary_result['error_message']}")
            continue

        if task == "decisions":
            decision_result = extract_key_decisions(
                meeting,
                model_name=args.model,
                provider=args.provider,
                base_url=args.base_url,
                prompt_version=args.prompt_version,
            )
            predictions["decisions_pred"] = decision_result.get("decisions_pred")
            raw_by_task["decisions"] = decision_result.get("raw_response", {}).get("decisions")
            parsed_by_task["decisions"] = decision_result.get("parsed_response", {}).get("decisions")
            if decision_result.get("parse_error"):
                parse_errors.append(f"decisions: {decision_result['parse_error']}")
            if decision_result.get("error_message"):
                error_messages.append(f"decisions: {decision_result['error_message']}")
            continue

        if task == "action_items":
            action_result = extract_action_items(
                meeting,
                model_name=args.model,
                provider=args.provider,
                base_url=args.base_url,
                prompt_version=args.prompt_version,
            )
            predictions["action_items_pred"] = action_result.get("action_items_pred")
            raw_by_task["action_items"] = action_result.get("raw_response", {}).get("action_items")
            parsed_by_task["action_items"] = action_result.get("parsed_response", {}).get("action_items")
            if action_result.get("parse_error"):
                parse_errors.append(f"action_items: {action_result['parse_error']}")
            if action_result.get("error_message"):
                error_messages.append(f"action_items: {action_result['error_message']}")
            continue

        if task == "open_questions":
            question_result = extract_open_questions(
                meeting,
                model_name=args.model,
                provider=args.provider,
                base_url=args.base_url,
                prompt_version=args.prompt_version,
            )
            predictions["open_questions_pred"] = question_result.get("open_questions_pred")
            raw_by_task["open_questions"] = question_result.get("raw_response", {}).get("open_questions")
            parsed_by_task["open_questions"] = question_result.get("parsed_response", {}).get("open_questions")
            if question_result.get("parse_error"):
                parse_errors.append(f"open_questions: {question_result['parse_error']}")
            if question_result.get("error_message"):
                error_messages.append(f"open_questions: {question_result['error_message']}")
            continue

        if task == "speaker_attribution":
            attribution_result = extract_speaker_attribution(
                meeting,
                model_name=args.model,
                provider=args.provider,
                base_url=args.base_url,
                prompt_version=args.prompt_version,
            )
            predictions["speaker_attribution_pred"] = attribution_result.get("speaker_attribution_pred")
            raw_by_task["speaker_attribution"] = attribution_result.get("raw_response", {}).get("speaker_attribution")
            parsed_by_task["speaker_attribution"] = attribution_result.get("parsed_response", {}).get("speaker_attribution")
            if attribution_result.get("parse_error"):
                parse_errors.append(f"speaker_attribution: {attribution_result['parse_error']}")
            if attribution_result.get("error_message"):
                error_messages.append(f"speaker_attribution: {attribution_result['error_message']}")
            continue

        pred, diagnostic = run_placeholder_task(task, meeting, args)
        predictions[task_to_column[task]] = pred
        raw_by_task[task] = diagnostic
        parsed_by_task[task] = pred

    latency_ms = int((time.perf_counter() - started) * 1000)
    return {
        **predictions,
        "raw_response": raw_by_task,
        "parsed_response": parsed_by_task,
        "is_valid_json": not parse_errors,
        "parse_error": "; ".join(parse_errors) if parse_errors else None,
        "latency_ms": latency_ms,
        "error_message": "; ".join(error_messages) if error_messages else None,
    }


def build_result_row(
    *,
    eval_run_id: uuid.UUID,
    meeting: dict[str, Any],
    args: argparse.Namespace,
    evaluation: dict[str, Any] | None = None,
    error_message: str | None = None,
    latency_ms: int | None = None,
) -> dict[str, Any]:
    evaluation = evaluation or {}
    return {
        "eval_run_id": eval_run_id,
        "meeting_id": str(meeting.get("id")),
        "source_run_id": meeting.get("run_id"),
        "minio_key": meeting.get("minio_key"),
        "language": meeting.get("language"),
        "meeting_type": meeting.get("meeting_type"),
        "noise_level": meeting.get("noise_level"),
        "model_name": args.model,
        "provider": args.provider,
        "summary_pred": evaluation.get("summary_pred"),
        "decisions_pred": evaluation.get("decisions_pred"),
        "action_items_pred": evaluation.get("action_items_pred"),
        "open_questions_pred": evaluation.get("open_questions_pred"),
        "speaker_attribution_pred": evaluation.get("speaker_attribution_pred"),
        "gold_summary": meeting.get("gold_summary"),
        "gold_decisions": meeting.get("gold_decisions"),
        "gold_action_items": meeting.get("gold_action_items"),
        "gold_open_questions": meeting.get("gold_open_questions"),
        "speakers": meeting.get("speakers"),
        "raw_response": evaluation.get("raw_response"),
        "parsed_response": evaluation.get("parsed_response"),
        "is_valid_json": evaluation.get("is_valid_json"),
        "parse_error": evaluation.get("parse_error"),
        "latency_ms": evaluation.get("latency_ms", latency_ms),
        "error_message": error_message or evaluation.get("error_message"),
    }


def insert_result(session: Session, row: dict[str, Any]) -> None:
    session.execute(insert(meeting_eval_results).values(**row))


def log_llm_placeholder_event(meeting: dict[str, Any], args: argparse.Namespace, tasks: list[str], latency_ms: int) -> None:
    """Best-effort event row for placeholder runs; no token usage is claimed."""
    try:
        from src.observability.llm_usage import log_llm_call

        log_llm_call(
            task_type="meeting_intelligence_eval",
            provider=args.provider,
            model_name=args.model,
            run_id=args.run_name,
            language=meeting.get("language"),
            document_id=str(meeting.get("id")),
            minio_key=meeting.get("minio_key"),
            latency_ms=latency_ms,
            success=True,
            metadata={
                "placeholder": True,
                "tasks": tasks,
                "source_run_id": meeting.get("run_id"),
                "meeting_type": meeting.get("meeting_type"),
                "noise_level": meeting.get("noise_level"),
                "prompt_version": args.prompt_version,
            },
        )
    except Exception:
        LOGGER.debug("LLM usage logging failed", exc_info=True)


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    args = parse_args()
    tasks = normalize_tasks(args.tasks)
    LOGGER.info(
        "Starting Meeting Intelligence evaluation | model=%s | provider=%s | tasks=%s | combined_extraction=%s",
        args.model,
        args.provider,
        tasks,
        args.combined_extraction,
    )

    session = get_session(args.database_url)
    eval_run_id = None
    batch_metrics = None
    try:
        meetings = load_meetings(
            session,
            dataset_run_id=args.dataset_run_id,
            languages=args.languages,
            meeting_types=args.meeting_types,
            noise_levels=args.noise_levels,
            limit=args.limit,
        )
        LOGGER.info("Loaded %d meeting fixture(s)", len(meetings))
        if args.dry_run:
            for meeting in meetings[:20]:
                LOGGER.info(
                    "DRY RUN %s | %s | %s | noise=%s | %s",
                    meeting.get("run_id"),
                    meeting.get("language"),
                    meeting.get("meeting_type"),
                    meeting.get("noise_level"),
                    meeting.get("minio_key"),
                )
            if args.combined_extraction:
                LOGGER.info("DRY RUN combined extraction mode: one LLM call per meeting.")
            return

        eval_run_id = create_eval_run(session, args, tasks)
        session.commit()
        batch_metrics = configure_batch_metrics("scripts/run_meeting_intelligence_evaluation.py", run_id=str(eval_run_id))
        LOGGER.info("Created meeting eval run: %s", eval_run_id)

        for index, meeting in enumerate(meetings, start=1):
            started = time.perf_counter()
            try:
                evaluation = evaluate_meeting(meeting, tasks, args)
                row = build_result_row(eval_run_id=eval_run_id, meeting=meeting, args=args, evaluation=evaluation)
                insert_result(session, row)
                session.commit()
                item_status = "error" if evaluation.get("error_message") else "success"
                for task in tasks:
                    batch_metrics.record_evaluation_item(f"meeting_{task}", item_status)
                placeholder_tasks = []
                if not args.combined_extraction:
                    placeholder_tasks = [
                        task
                        for task in tasks
                        if task
                        not in {
                            "summary",
                            "decisions",
                            "action_items",
                            "open_questions",
                            "speaker_attribution",
                        }
                    ]
                if placeholder_tasks:
                    log_llm_placeholder_event(meeting, args, placeholder_tasks, evaluation.get("latency_ms") or 0)
                LOGGER.info(
                    "[%03d/%03d] Stored placeholder eval result | language=%s | meeting_type=%s | noise=%s | %s",
                    index,
                    len(meetings),
                    meeting.get("language"),
                    meeting.get("meeting_type"),
                    meeting.get("noise_level"),
                    meeting.get("minio_key"),
                )
            except Exception as exc:
                session.rollback()
                latency_ms = int((time.perf_counter() - started) * 1000)
                row = build_result_row(
                    eval_run_id=eval_run_id,
                    meeting=meeting,
                    args=args,
                    error_message=str(exc),
                    latency_ms=latency_ms,
                )
                insert_result(session, row)
                session.commit()
                if batch_metrics is not None:
                    for task in tasks:
                        batch_metrics.record_evaluation_item(f"meeting_{task}", "error")
                LOGGER.exception("Meeting evaluation failed for %s", meeting.get("minio_key"))

        finish_eval_run(session, eval_run_id, "completed")
        session.commit()
        LOGGER.info("Meeting eval run completed: %s", eval_run_id)
        try:
            from src.evaluation.meeting_metrics import format_meeting_eval_summary, summarize_meeting_eval_run

            print(format_meeting_eval_summary(summarize_meeting_eval_run(str(eval_run_id), args.database_url)))
        except Exception:
            LOGGER.debug("Could not print meeting eval metrics summary", exc_info=True)
    except Exception as exc:
        session.rollback()
        if eval_run_id is not None:
            finish_eval_run(session, eval_run_id, "failed", str(exc))
            session.commit()
        LOGGER.exception("Meeting Intelligence evaluation failed")
        raise
    finally:
        if batch_metrics is not None:
            batch_metrics.push()
        session.close()


if __name__ == "__main__":
    main()
