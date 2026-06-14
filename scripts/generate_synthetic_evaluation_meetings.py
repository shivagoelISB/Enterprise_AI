#!/usr/bin/env python3
"""Generate synthetic meeting transcripts for Meeting Intelligence evaluation."""

from __future__ import annotations

import argparse
import hashlib
import io
import json
import logging
import os
import random
import re
import sys
import time
import urllib.parse
import uuid
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from dotenv import load_dotenv
from sqlalchemy import (
    BigInteger,
    Boolean,
    Column,
    DateTime,
    Index,
    Integer,
    MetaData,
    String,
    Table,
    Text,
    UniqueConstraint,
    create_engine,
    text as sql_text,
)
from sqlalchemy.dialects.postgresql import JSONB, UUID, insert
from sqlalchemy.orm import Session, sessionmaker

try:
    from openai import OpenAI
except ModuleNotFoundError:
    OpenAI = None

try:
    from minio import Minio
    from minio.error import S3Error
except ModuleNotFoundError:
    Minio = None
    S3Error = Exception

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

load_dotenv()

LOGGER = logging.getLogger("synthetic_evaluation_meetings")
PROMPT_VERSION = "synthetic_meeting_eval_v1"
LANGUAGES = ["en", "ar", "mixed"]
NOISE_LEVELS = ["clean", "low", "medium", "high", "mixed"]
MEETING_TYPES = [
    "project_status_update",
    "vendor_review",
    "incident_response",
    "compliance_review",
    "budget_planning",
    "risk_review",
    "product_planning",
    "operations_review",
    "customer_escalation",
    "data_governance_review",
]

SPEAKER_POOL = [
    ("Aisha Rahman", "عائشة رحمن"),
    ("Omar Haddad", "عمر حداد"),
    ("Fatima Al Nouri", "فاطمة النوري"),
    ("Khalid Mansour", "خالد منصور"),
    ("Sara Khan", "سارة خان"),
    ("Rohan Mehta", "روهان ميهتا"),
    ("Layla Farouk", "ليلى فاروق"),
    ("David Chen", "ديفيد تشين"),
    ("Mariam Yusuf", "مريم يوسف"),
    ("Nikhil Rao", "نيخيل راو"),
]

ROLES = [
    "Chair",
    "Project Manager",
    "Finance Lead",
    "Compliance Officer",
    "Vendor Manager",
    "Operations Lead",
    "Technical Lead",
    "Data Steward",
    "Customer Support Lead",
]

MIXED_TERMS = [
    "action item",
    "follow-up",
    "SLA",
    "dashboard",
    "compliance",
    "budget",
    "deployment",
    "escalation",
    "audit",
    "data quality",
]

MEETING_CONTEXT = {
    "project_status_update": "milestones, blockers, deployment dates, delivery risks",
    "vendor_review": "SLA performance, contract obligations, service credits, remediation",
    "incident_response": "incident timeline, containment, customer impact, root cause",
    "compliance_review": "audit findings, policy exceptions, evidence collection, controls",
    "budget_planning": "forecast changes, approvals, savings targets, funding gaps",
    "risk_review": "risk register, mitigations, ownership, escalation thresholds",
    "product_planning": "roadmap scope, launch readiness, customer feedback, tradeoffs",
    "operations_review": "KPIs, capacity, backlog, process improvements",
    "customer_escalation": "customer impact, executive updates, remediation commitments",
    "data_governance_review": "data quality, stewardship, lineage, access controls",
}

metadata = MetaData()

sample_meetings_for_evaluation = Table(
    "sample_meetings_for_evaluation",
    metadata,
    Column("id", UUID(as_uuid=True), primary_key=True, server_default=sql_text("gen_random_uuid()")),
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
    Column("gold_decisions", JSONB, nullable=False, server_default=sql_text("'[]'::jsonb")),
    Column("gold_action_items", JSONB, nullable=False, server_default=sql_text("'[]'::jsonb")),
    Column("gold_open_questions", JSONB, nullable=False, server_default=sql_text("'[]'::jsonb")),
    Column("noise_level", Text),
    Column("noise_profile", JSONB, nullable=False, server_default=sql_text("'{}'::jsonb")),
    Column("model_name", Text, nullable=False),
    Column("prompt_version", Text),
    Column("file_size_bytes", BigInteger, nullable=False),
    Column("content_sha256", Text, nullable=False),
    Column("created_at", DateTime(timezone=True), nullable=False),
    Column("uploaded_at", DateTime(timezone=True), nullable=False),
    Column("is_active", Boolean, nullable=False, default=True),
    UniqueConstraint("minio_key", name="uq_sample_meetings_for_evaluation_minio_key"),
    Index("idx_sample_meetings_eval_run_id", "run_id"),
    Index("idx_sample_meetings_eval_language", "language"),
    Index("idx_sample_meetings_eval_meeting_type", "meeting_type"),
    Index("idx_sample_meetings_eval_noise_level", "noise_level"),
    Index("idx_sample_meetings_eval_model_name", "model_name"),
    Index("idx_sample_meetings_eval_created_at", "created_at"),
)


@dataclass(frozen=True)
class MeetingSpec:
    sequence: int
    language: str
    meeting_type: str
    duration_minutes: int
    speaker_count: int
    noise_level: str
    speakers: list[dict[str, str]]


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Generate synthetic meeting transcripts for evaluation.")
    parser.add_argument("--model", default=os.getenv("SYNTHETIC_MEETING_MODEL", os.getenv("LLM_MODEL", "qwen2.5:3b")))
    parser.add_argument("--base-url", default=os.getenv("LLM_BASE_URL", "http://localhost:11434"))
    parser.add_argument("--llm-timeout", type=int, default=int(os.getenv("LLM_TIMEOUT", "300")))
    parser.add_argument("--temperature", type=float, default=0.75)
    parser.add_argument("--num-meetings", type=int, default=50)
    parser.add_argument("--languages", nargs="+", choices=LANGUAGES, default=["en"])
    parser.add_argument("--duration-minutes-min", type=int, default=5)
    parser.add_argument("--duration-minutes-max", type=int, default=15)
    parser.add_argument("--min-speakers", type=int, default=2)
    parser.add_argument("--max-speakers", type=int, default=5)
    parser.add_argument("--noise-level", choices=NOISE_LEVELS, default="mixed")
    parser.add_argument("--bucket", default=os.getenv("MINIO_BUCKET", "enterprise-ai-docs"))
    parser.add_argument("--minio-prefix", default="evaluation_meetings")
    parser.add_argument("--run-id", default=None)
    parser.add_argument("--database-url", default=default_database_url())
    parser.add_argument("--minio-endpoint", default=os.getenv("MINIO_ENDPOINT", "localhost:9000"))
    parser.add_argument("--minio-access-key", default=os.getenv("MINIO_ROOT_USER", "admin"))
    parser.add_argument("--minio-secret-key", default=os.getenv("MINIO_ROOT_PASSWORD", "devpassword123"))
    parser.add_argument("--minio-secure", action="store_true")
    parser.add_argument("--seed", type=int, default=None)
    parser.add_argument("--overwrite", action="store_true")
    parser.add_argument("--dry-run", action="store_true")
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


def openai_base_url(base_url: str) -> str:
    trimmed = base_url.rstrip("/")
    return trimmed if trimmed.endswith("/v1") else f"{trimmed}/v1"


def resolve_run_id(args: argparse.Namespace) -> str:
    return args.run_id.strip().strip("/") if args.run_id else datetime.now().strftime("run_%Y%m%d_%H%M%S")


def choose_noise_level(args: argparse.Namespace, rng: random.Random) -> str:
    if args.noise_level != "mixed":
        return args.noise_level
    return rng.choices(["clean", "low", "medium", "high"], weights=[0.15, 0.35, 0.35, 0.15], k=1)[0]


def get_session(database_url: str) -> Session:
    engine = create_engine(database_url, pool_pre_ping=True)
    metadata.create_all(engine)
    return sessionmaker(bind=engine)()


def get_minio_client(args: argparse.Namespace) -> Minio:
    if Minio is None:
        raise RuntimeError("The 'minio' package is required unless running with --dry-run.")
    return Minio(
        args.minio_endpoint,
        access_key=args.minio_access_key,
        secret_key=args.minio_secret_key,
        secure=args.minio_secure,
    )


def ensure_bucket(client: Minio, bucket: str) -> None:
    try:
        if not client.bucket_exists(bucket):
            client.make_bucket(bucket)
            LOGGER.info("Created MinIO bucket: %s", bucket)
    except S3Error:
        LOGGER.exception("Unable to verify/create MinIO bucket '%s'", bucket)
        raise


def build_speakers(language: str, speaker_count: int, rng: random.Random) -> list[dict[str, str]]:
    selected = rng.sample(SPEAKER_POOL, speaker_count)
    roles = rng.sample(ROLES, speaker_count)
    speakers = []
    for index, ((english_name, arabic_name), role) in enumerate(zip(selected, roles), start=1):
        display_name = arabic_name if language == "ar" and rng.random() < 0.55 else english_name
        speakers.append({"speaker_id": f"S{index:02d}", "display_name": display_name, "role": role})
    return speakers


def build_specs(args: argparse.Namespace, rng: random.Random) -> list[MeetingSpec]:
    specs = []
    for language in args.languages:
        for sequence in range(1, args.num_meetings + 1):
            speaker_count = rng.randint(args.min_speakers, args.max_speakers)
            specs.append(
                MeetingSpec(
                    sequence=sequence,
                    language=language,
                    meeting_type=rng.choice(MEETING_TYPES),
                    duration_minutes=rng.randint(args.duration_minutes_min, args.duration_minutes_max),
                    speaker_count=speaker_count,
                    noise_level=choose_noise_level(args, rng),
                    speakers=build_speakers(language, speaker_count, rng),
                )
            )
    return specs


def slugify(value: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", value.lower()).strip("-")


def object_key(prefix: str, run_id: str, spec: MeetingSpec) -> str:
    file_name = f"{slugify(spec.meeting_type)}-{spec.sequence:03d}-{spec.noise_level}.txt"
    return f"{prefix.strip('/')}/{run_id}/{spec.language}/{spec.meeting_type}/{file_name}"


def build_prompt(spec: MeetingSpec) -> str:
    approx_segments = segment_range(spec.duration_minutes)
    speaker_json = json.dumps(spec.speakers, ensure_ascii=False)
    language_rule = {
        "en": "Write the transcript in English.",
        "ar": "Write mostly formal Arabic, keeping speaker names stable and using occasional enterprise terms.",
        "mixed": "Use 60-80% primary language with 20-40% English-Arabic code switching.",
    }[spec.language]
    noise_rule = noise_prompt(spec.noise_level)
    no_decision_rule = "Some meetings may have no decisions or no action items; choose realistically for this scenario."
    return f"""\
Generate one realistic synthetic enterprise meeting transcript as strict JSON only.

Meeting type: {spec.meeting_type}
Vocabulary focus: {MEETING_CONTEXT[spec.meeting_type]}
Language mode: {spec.language}
{language_rule}
Duration minutes: {spec.duration_minutes}
Approximate transcript segment count: {approx_segments[0]} to {approx_segments[1]}
Speakers JSON: {speaker_json}
Noise level: {spec.noise_level}
{noise_rule}

Return exactly this JSON shape:
{{
  "meeting_title": "...",
  "meeting_type": "{spec.meeting_type}",
  "language": "{spec.language}",
  "duration_minutes": {spec.duration_minutes},
  "speakers": {speaker_json},
  "transcript_segments": [
    {{"speaker_id": "S01", "speaker_name": "...", "start_time_ms": 0, "end_time_ms": 12000, "text": "..."}}
  ],
  "gold_summary": "4-6 sentence summary.",
  "gold_decisions": [
    {{"decision": "...", "made_by": "S01 or speaker name", "source_quote": "exact quote from transcript", "confidence": "high"}}
  ],
  "gold_action_items": [
    {{"title": "...", "description": "...", "assigned_to": "S01 or null", "assigned_name": "... or null", "due_date": "YYYY-MM-DD or null", "priority": "low|medium|high", "source_quote": "exact quote from transcript"}}
  ],
  "gold_open_questions": [
    {{"question": "...", "owner": "S01/name or null", "source_quote": "exact quote from transcript"}}
  ]
}}

Requirements:
- Segment timestamps must be monotonically increasing and stay within the target duration.
- Each action item, decision, and open question must be grounded in a source_quote that appears in transcript_segments text.
- Include intentional edge cases where appropriate: missing due dates, ambiguous owners, decisions without action items, or no decisions.
- Mixed language should include terms like: {", ".join(MIXED_TERMS)}.
- Do not mention that the transcript is synthetic.
- Return JSON only. No markdown fences.
{no_decision_rule}
"""


def segment_range(duration_minutes: int) -> tuple[int, int]:
    if duration_minutes <= 6:
        return 25, 40
    if duration_minutes <= 11:
        return 45, 75
    return 70, 110


def noise_prompt(noise_level: str) -> str:
    if noise_level == "clean":
        return "Keep the transcript clean and well punctuated."
    if noise_level == "low":
        return "Add light filler words, minor repetitions, and small code-switching."
    if noise_level == "medium":
        return "Add interruptions, broken sentences, mild ASR-like errors, repeated phrases, and occasional unclear owner references."
    return (
        "Add more interruptions, [overlap], [inaudible], corrected decisions, ambiguous action ownership, "
        "missing due dates, informal wording, and mild character corruption while keeping the transcript readable."
    )


def call_llm(client: OpenAI, args: argparse.Namespace, spec: MeetingSpec, minio_key: str) -> tuple[dict[str, Any], Any, int, str]:
    prompt = build_prompt(spec)
    started = time.perf_counter()
    response = client.chat.completions.create(
        model=args.model,
        temperature=args.temperature,
        max_tokens=6000,
        extra_body={"options": {"num_ctx": 8192}},
        messages=[
            {"role": "system", "content": "You generate strict JSON evaluation fixtures for enterprise meeting intelligence."},
            {"role": "user", "content": prompt},
        ],
    )
    latency_ms = int((time.perf_counter() - started) * 1000)
    raw = response.choices[0].message.content.strip()
    return parse_json(raw), response.usage, latency_ms, prompt


def parse_json(raw: str) -> dict[str, Any]:
    cleaned = re.sub(r"^```[a-zA-Z]*\n?", "", raw.strip())
    cleaned = re.sub(r"\n?```$", "", cleaned).strip()
    try:
        return json.loads(cleaned)
    except json.JSONDecodeError:
        start = cleaned.find("{")
        end = cleaned.rfind("}")
        if start != -1 and end != -1 and end > start:
            return json.loads(cleaned[start : end + 1])
        raise


def validate_and_normalize(data: dict[str, Any], spec: MeetingSpec) -> dict[str, Any]:
    required = ["meeting_title", "transcript_segments", "gold_summary"]
    for key in required:
        if not data.get(key):
            raise ValueError(f"Missing required key: {key}")

    data["meeting_type"] = spec.meeting_type
    data["language"] = spec.language
    data["duration_minutes"] = spec.duration_minutes
    data["speakers"] = normalize_speakers(data.get("speakers"), spec.speakers)
    data["transcript_segments"] = normalize_segments(data.get("transcript_segments"), data["speakers"], spec.duration_minutes)
    for key in ["gold_decisions", "gold_action_items", "gold_open_questions"]:
        if not isinstance(data.get(key), list):
            data[key] = []
    return data


def normalize_speakers(value: Any, fallback: list[dict[str, str]]) -> list[dict[str, str]]:
    if not isinstance(value, list) or not value:
        return fallback
    result = []
    fallback_by_id = {speaker["speaker_id"]: speaker for speaker in fallback}
    for item in value:
        if not isinstance(item, dict):
            continue
        speaker_id = str(item.get("speaker_id") or "").strip()
        if speaker_id not in fallback_by_id:
            continue
        base = fallback_by_id[speaker_id]
        result.append(
            {
                "speaker_id": speaker_id,
                "display_name": str(item.get("display_name") or item.get("speaker_name") or base["display_name"]),
                "role": str(item.get("role") or base["role"]),
            }
        )
    return result or fallback


def normalize_segments(value: Any, speakers: list[dict[str, str]], duration_minutes: int) -> list[dict[str, Any]]:
    if not isinstance(value, list) or not value:
        raise ValueError("transcript_segments must be a non-empty list")
    speaker_by_id = {speaker["speaker_id"]: speaker for speaker in speakers}
    max_end = duration_minutes * 60_000
    normalized = []
    cursor = 0
    for item in value:
        if not isinstance(item, dict):
            continue
        speaker_id = str(item.get("speaker_id") or "").strip()
        if speaker_id not in speaker_by_id:
            speaker_id = speakers[len(normalized) % len(speakers)]["speaker_id"]
        text = str(item.get("text") or "").strip()
        if not text:
            continue
        start = max(cursor, int(item.get("start_time_ms") or cursor))
        end = int(item.get("end_time_ms") or (start + 12_000))
        end = min(max(end, start + 1000), max_end)
        normalized.append(
            {
                "speaker_id": speaker_id,
                "speaker_name": speaker_by_id[speaker_id]["display_name"],
                "start_time_ms": start,
                "end_time_ms": end,
                "text": text,
            }
        )
        cursor = end
        if cursor >= max_end:
            break
    if not normalized:
        raise ValueError("No valid transcript segments")
    return normalized


def build_noise_profile(noise_level: str, language: str) -> dict[str, bool]:
    return {
        "filler_words": noise_level in {"low", "medium", "high"},
        "interruptions": noise_level in {"medium", "high"},
        "overlap_markers": noise_level == "high",
        "asr_errors": noise_level in {"medium", "high"},
        "code_switching": language == "mixed" or noise_level in {"low", "medium", "high"},
        "ambiguous_owners": noise_level in {"medium", "high"},
        "corrected_decisions": noise_level == "high",
        "missing_due_dates": noise_level in {"medium", "high"},
    }


def format_ts(ms: int) -> str:
    total_seconds = ms // 1000
    hours = total_seconds // 3600
    minutes = (total_seconds % 3600) // 60
    seconds = total_seconds % 60
    return f"{hours:02d}:{minutes:02d}:{seconds:02d}"


def render_transcript_text(data: dict[str, Any]) -> str:
    lines = [
        f"Meeting Title: {data['meeting_title']}",
        f"Meeting Type: {data['meeting_type']}",
        f"Language: {data['language']}",
        f"Duration: {data['duration_minutes']} minutes",
        "Speakers:",
    ]
    for speaker in data["speakers"]:
        lines.append(f"- {speaker['speaker_id']} / {speaker['display_name']} / {speaker['role']}")
    lines.append("")
    for segment in data["transcript_segments"]:
        lines.append(
            f"[{format_ts(segment['start_time_ms'])} - {format_ts(segment['end_time_ms'])}] "
            f"{segment['speaker_id']} {segment['speaker_name']}: {segment['text']}"
        )
    return "\n".join(lines) + "\n"


def upload_text(client: Minio, bucket: str, key: str, text: str) -> int:
    payload = text.encode("utf-8")
    client.put_object(bucket, key, io.BytesIO(payload), len(payload), content_type="text/plain; charset=utf-8")
    return len(payload)


def sha256_text(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def row_exists(session: Session, key: str) -> bool:
    from sqlalchemy import select

    return session.execute(select(sample_meetings_for_evaluation.c.id).where(sample_meetings_for_evaluation.c.minio_key == key)).first() is not None


def upsert_metadata(
    session: Session,
    *,
    bucket: str,
    key: str,
    data: dict[str, Any],
    run_id: str,
    model_name: str,
    prompt_version: str,
    noise_level: str,
    noise_profile: dict,
    file_size_bytes: int,
    content_hash: str,
) -> None:
    now = datetime.now(timezone.utc)
    row = {
        "id": uuid.uuid4(),
        "run_id": run_id,
        "minio_bucket": bucket,
        "minio_key": key,
        "file_name": key.rsplit("/", 1)[-1],
        "meeting_title": data["meeting_title"],
        "meeting_type": data["meeting_type"],
        "language": data["language"],
        "duration_minutes": data["duration_minutes"],
        "speaker_count": len(data["speakers"]),
        "speakers": data["speakers"],
        "transcript_segments": data["transcript_segments"],
        "full_transcript": render_transcript_text(data),
        "gold_summary": data.get("gold_summary"),
        "gold_decisions": data.get("gold_decisions") or [],
        "gold_action_items": data.get("gold_action_items") or [],
        "gold_open_questions": data.get("gold_open_questions") or [],
        "noise_level": noise_level,
        "noise_profile": noise_profile,
        "model_name": model_name,
        "prompt_version": prompt_version,
        "file_size_bytes": file_size_bytes,
        "content_sha256": content_hash,
        "created_at": now,
        "uploaded_at": now,
        "is_active": True,
    }
    stmt = insert(sample_meetings_for_evaluation).values(**row)
    updates = {column.name: stmt.excluded[column.name] for column in sample_meetings_for_evaluation.columns if column.name not in {"id", "created_at"}}
    session.execute(stmt.on_conflict_do_update(constraint="uq_sample_meetings_for_evaluation_minio_key", set_=updates))


def log_llm_event(
    *,
    args: argparse.Namespace,
    spec: MeetingSpec,
    run_id: str,
    minio_key: str,
    prompt: str,
    output: str | None,
    usage: Any,
    latency_ms: int,
    success: bool,
    error_message: str | None = None,
) -> None:
    try:
        from src.observability.llm_usage import log_llm_call

        log_llm_call(
            task_type="synthetic_meeting_generation",
            provider="ollama",
            model_name=args.model,
            language=spec.language,
            minio_key=minio_key,
            input_text=prompt,
            output_text=output,
            usage=usage,
            latency_ms=latency_ms,
            success=success,
            error_message=error_message,
            metadata={
                "run_id": run_id,
                "meeting_type": spec.meeting_type,
                "duration_minutes": spec.duration_minutes,
                "speaker_count": spec.speaker_count,
                "noise_level": spec.noise_level,
                "prompt_version": PROMPT_VERSION,
            },
        )
    except Exception:
        LOGGER.debug("LLM usage logging failed", exc_info=True)


def generate_one(client: OpenAI, args: argparse.Namespace, spec: MeetingSpec, run_id: str, minio_key: str) -> dict[str, Any]:
    last_error = None
    for attempt in range(1, 3):
        prompt = build_prompt(spec)
        started = time.perf_counter()
        usage = None
        raw_output = None
        try:
            data, usage, latency_ms, prompt = call_llm(client, args, spec, minio_key)
            raw_output = json.dumps(data, ensure_ascii=False)
            normalized = validate_and_normalize(data, spec)
            log_llm_event(args=args, spec=spec, run_id=run_id, minio_key=minio_key, prompt=prompt, output=raw_output, usage=usage, latency_ms=latency_ms, success=True)
            return normalized
        except Exception as exc:
            last_error = exc
            latency_ms = int((time.perf_counter() - started) * 1000)
            log_llm_event(args=args, spec=spec, run_id=run_id, minio_key=minio_key, prompt=prompt, output=raw_output, usage=usage, latency_ms=latency_ms, success=False, error_message=str(exc))
            LOGGER.warning("Meeting generation attempt %d failed for %s: %s", attempt, minio_key, exc)
    raise RuntimeError(f"Failed after retry: {last_error}")


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    args = parse_args()
    rng = random.Random(args.seed)
    run_id = resolve_run_id(args)
    specs = build_specs(args, rng)

    LOGGER.info(
        "Synthetic meeting generation startup | model=%s | run_id=%s | languages=%s | num_meetings=%d | "
        "duration_range=%d-%d | speaker_count_range=%d-%d | noise_mode=%s | bucket=%s | prefix=%s",
        args.model,
        run_id,
        ",".join(args.languages),
        args.num_meetings,
        args.duration_minutes_min,
        args.duration_minutes_max,
        args.min_speakers,
        args.max_speakers,
        args.noise_level,
        args.bucket,
        args.minio_prefix,
    )

    if args.dry_run:
        for spec in specs[:20]:
            LOGGER.info(
                "DRY RUN %03d | %s | %s | speakers=%d | duration=%d | noise=%s | %s",
                spec.sequence,
                spec.language,
                spec.meeting_type,
                spec.speaker_count,
                spec.duration_minutes,
                spec.noise_level,
                object_key(args.minio_prefix, run_id, spec),
            )
        return

    if OpenAI is None:
        raise RuntimeError("The 'openai' package is required unless running with --dry-run.")
    llm_client = OpenAI(base_url=openai_base_url(args.base_url), api_key="ollama", timeout=args.llm_timeout)
    minio_client = get_minio_client(args)
    ensure_bucket(minio_client, args.bucket)
    session = get_session(args.database_url)

    created = 0
    failed = 0
    try:
        for index, spec in enumerate(specs, start=1):
            minio_key = object_key(args.minio_prefix, run_id, spec)
            if not args.overwrite and row_exists(session, minio_key):
                LOGGER.info("[%03d/%03d] Skipping existing %s", index, len(specs), minio_key)
                continue
            try:
                data = generate_one(llm_client, args, spec, run_id, minio_key)
                transcript_text = render_transcript_text(data)
                file_size = upload_text(minio_client, args.bucket, minio_key, transcript_text)
                upsert_metadata(
                    session,
                    bucket=args.bucket,
                    key=minio_key,
                    data=data,
                    run_id=run_id,
                    model_name=args.model,
                    prompt_version=PROMPT_VERSION,
                    noise_level=spec.noise_level,
                    noise_profile=build_noise_profile(spec.noise_level, spec.language),
                    file_size_bytes=file_size,
                    content_hash=sha256_text(transcript_text),
                )
                session.commit()
                created += 1
                LOGGER.info(
                    "[%03d/%03d] Uploaded meeting | language=%s | meeting_type=%s | speaker_count=%d | "
                    "duration_minutes=%d | noise_level=%s | minio_key=%s | file_size_bytes=%d",
                    index,
                    len(specs),
                    spec.language,
                    spec.meeting_type,
                    spec.speaker_count,
                    spec.duration_minutes,
                    spec.noise_level,
                    minio_key,
                    file_size,
                )
            except Exception:
                failed += 1
                session.rollback()
                LOGGER.exception("[%03d/%03d] Meeting generation failed for %s", index, len(specs), minio_key)
                continue
    finally:
        session.close()

    LOGGER.info("Done. Created/updated: %d, failed: %d, total planned: %d", created, failed, len(specs))


if __name__ == "__main__":
    main()
