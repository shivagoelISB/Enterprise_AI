#!/usr/bin/env python3
"""Evaluate synthetic meeting speaker identity matching via profile embeddings."""

from __future__ import annotations

import argparse
import logging
import math
import os
import sys
import urllib.parse
import uuid
from collections import defaultdict
from pathlib import Path
from typing import Any

from dotenv import load_dotenv
from sqlalchemy import (
    BigInteger,
    Boolean,
    CheckConstraint,
    Column,
    DateTime,
    Float,
    ForeignKey,
    Index,
    Integer,
    MetaData,
    Table,
    Text,
    and_,
    create_engine,
    select,
    text as sql_text,
)
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.orm import Session, sessionmaker

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

load_dotenv()

LOGGER = logging.getLogger("speaker_identity_matching_eval")
DEFAULT_EMBEDDING_MODEL = "paraphrase-multilingual-MiniLM-L12-v2"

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

synthetic_speaker_profiles = Table(
    "synthetic_speaker_profiles",
    metadata,
    Column("id", UUID(as_uuid=True), primary_key=True, server_default=sql_text("gen_random_uuid()")),
    Column("speaker_code", Text, unique=True, nullable=False),
    Column("english_name", Text, nullable=False),
    Column("arabic_name", Text),
    Column("canonical_profile_text", Text, nullable=False),
    Column("embedding", JSONB),
    Column("embedding_model", Text),
    Column("created_at", DateTime(timezone=True), nullable=False, server_default=sql_text("now()")),
    Column("updated_at", DateTime(timezone=True), nullable=False, server_default=sql_text("now()")),
    Index("idx_synthetic_speaker_profiles_speaker_code", "speaker_code"),
)

synthetic_speaker_identity_eval = Table(
    "synthetic_speaker_identity_eval",
    metadata,
    Column("id", UUID(as_uuid=True), primary_key=True, server_default=sql_text("gen_random_uuid()")),
    Column("meeting_id", UUID(as_uuid=True), ForeignKey("sample_meetings_for_evaluation.id")),
    Column("local_speaker_id", Text, nullable=False),
    Column("local_speaker_name", Text),
    Column("predicted_speaker_code", Text),
    Column("expected_speaker_code", Text),
    Column("similarity_score", Float),
    Column("embedding_model", Text),
    Column("match_status", Text, nullable=False),
    Column("created_at", DateTime(timezone=True), nullable=False, server_default=sql_text("now()")),
    CheckConstraint(
        "match_status IN ('correct', 'incorrect', 'unknown')",
        name="ck_synthetic_speaker_identity_eval_status",
    ),
    Index("idx_synthetic_speaker_identity_eval_meeting_id", "meeting_id"),
    Index("idx_synthetic_speaker_identity_eval_predicted", "predicted_speaker_code"),
    Index("idx_synthetic_speaker_identity_eval_expected", "expected_speaker_code"),
    Index("idx_synthetic_speaker_identity_eval_status", "match_status"),
    Index("idx_synthetic_speaker_identity_eval_created_at", "created_at"),
)

KNOWN_SPEAKERS: list[dict[str, str]] = [
    {"speaker_code": "aisha_rahman", "english_name": "Aisha Rahman", "arabic_name": "عائشة رحمن"},
    {"speaker_code": "omar_haddad", "english_name": "Omar Haddad", "arabic_name": "عمر حداد"},
    {"speaker_code": "fatima_al_nouri", "english_name": "Fatima Al Nouri", "arabic_name": "فاطمة النوري"},
    {"speaker_code": "khalid_mansour", "english_name": "Khalid Mansour", "arabic_name": "خالد منصور"},
    {"speaker_code": "sara_khan", "english_name": "Sara Khan", "arabic_name": "سارة خان"},
    {"speaker_code": "rohan_mehta", "english_name": "Rohan Mehta", "arabic_name": "روهان ميهتا"},
    {"speaker_code": "layla_farouk", "english_name": "Layla Farouk", "arabic_name": "ليلى فاروق"},
    {"speaker_code": "david_chen", "english_name": "David Chen", "arabic_name": "ديفيد تشين"},
    {"speaker_code": "mariam_yusuf", "english_name": "Mariam Yusuf", "arabic_name": "مريم يوسف"},
    {"speaker_code": "nikhil_rao", "english_name": "Nikhil Rao", "arabic_name": "نيخيل راو"},
]


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Evaluate synthetic speaker identity matching.")
    parser.add_argument("--limit", type=int, default=None)
    parser.add_argument("--meeting-id", default=None)
    parser.add_argument("--run-id", default=None)
    parser.add_argument("--embedding-model", default=os.getenv("EMBEDDING_MODEL", DEFAULT_EMBEDDING_MODEL))
    parser.add_argument("--reset-results", action="store_true")
    parser.add_argument("--top-k", type=int, default=1)
    parser.add_argument("--database-url", default=default_database_url())
    args = parser.parse_args()
    if args.top_k < 1:
        parser.error("--top-k must be at least 1")
    return args


def default_database_url() -> str:
    if os.getenv("DATABASE_URL"):
        return os.environ["DATABASE_URL"]
    user = urllib.parse.quote_plus(os.getenv("POSTGRES_USER", "aiuser"))
    password = urllib.parse.quote_plus(os.getenv("POSTGRES_PASSWORD", "postgres123"))
    host = os.getenv("POSTGRES_HOST", "localhost")
    port = os.getenv("POSTGRES_PORT", "5432")
    database = os.getenv("POSTGRES_DB", "enterprise_ai")
    return f"postgresql://{user}:{password}@{host}:{port}/{database}"


def parse_meeting_id(value: str | None) -> uuid.UUID | None:
    if not value:
        return None
    try:
        return uuid.UUID(value)
    except ValueError as exc:
        raise SystemExit(f"Invalid --meeting-id UUID: {value}") from exc


def get_session(database_url: str) -> Session:
    engine = create_engine(database_url, pool_pre_ping=True)
    metadata.create_all(engine, tables=[synthetic_speaker_profiles, synthetic_speaker_identity_eval])
    return sessionmaker(bind=engine)()


def normalize_name(value: Any) -> str:
    return " ".join(str(value or "").strip().casefold().split())


def expected_code_by_name() -> dict[str, str]:
    mapping: dict[str, str] = {}
    for speaker in KNOWN_SPEAKERS:
        mapping[normalize_name(speaker["english_name"])] = speaker["speaker_code"]
        mapping[normalize_name(speaker["arabic_name"])] = speaker["speaker_code"]
    return mapping


def embed_texts_safely(texts: list[str], embedding_model: str) -> list[list[float] | None]:
    os.environ["EMBEDDING_MODEL"] = embedding_model
    try:
        from src.services.embeddings.embedder import embed_texts

        embeddings = embed_texts(texts)
        if len(embeddings) != len(texts):
            LOGGER.warning(
                "Embedding service returned %d vectors for %d texts; speaker matches will be unknown.",
                len(embeddings),
                len(texts),
            )
            return [None for _ in texts]
        return [[float(value) for value in embedding] for embedding in embeddings]
    except Exception as exc:
        LOGGER.warning("Embedding service unavailable; speaker matches will be unknown: %s", exc)
        return [None for _ in texts]


def cosine_similarity(left: list[float], right: list[float]) -> float | None:
    if len(left) != len(right) or not left:
        return None
    dot = sum(a * b for a, b in zip(left, right))
    left_norm = math.sqrt(sum(a * a for a in left))
    right_norm = math.sqrt(sum(b * b for b in right))
    if left_norm == 0 or right_norm == 0:
        return None
    return dot / (left_norm * right_norm)


def load_meetings(
    session: Session,
    *,
    meeting_id: uuid.UUID | None,
    run_id: str | None,
    limit: int | None,
) -> list[dict[str, Any]]:
    conditions = []
    if "is_active" in sample_meetings_for_evaluation.c:
        conditions.append(sample_meetings_for_evaluation.c.is_active.is_(True))
    if meeting_id:
        conditions.append(sample_meetings_for_evaluation.c.id == meeting_id)
    if run_id:
        conditions.append(sample_meetings_for_evaluation.c.run_id == run_id)

    stmt = select(sample_meetings_for_evaluation)
    if conditions:
        stmt = stmt.where(and_(*conditions))
    stmt = stmt.order_by(sample_meetings_for_evaluation.c.created_at.asc())
    if limit:
        stmt = stmt.limit(limit)
    return [dict(row) for row in session.execute(stmt).mappings().all()]


def load_profiles(session: Session, embedding_model: str) -> list[dict[str, Any]]:
    rows = (
        session.execute(
            select(synthetic_speaker_profiles)
            .where(synthetic_speaker_profiles.c.embedding.is_not(None))
            .where(synthetic_speaker_profiles.c.embedding_model == embedding_model)
            .order_by(synthetic_speaker_profiles.c.speaker_code.asc())
        )
        .mappings()
        .all()
    )
    profiles = [dict(row) for row in rows if isinstance(row.get("embedding"), list)]
    if not profiles:
        LOGGER.warning(
            "No profile embeddings found for model '%s'. Run create_synthetic_speaker_embeddings.py first.",
            embedding_model,
        )
    return profiles


def reset_results(session: Session, *, meeting_id: uuid.UUID | None, run_id: str | None) -> int:
    if meeting_id:
        stmt = synthetic_speaker_identity_eval.delete().where(
            synthetic_speaker_identity_eval.c.meeting_id == meeting_id
        )
    elif run_id:
        meeting_ids = select(sample_meetings_for_evaluation.c.id).where(sample_meetings_for_evaluation.c.run_id == run_id)
        stmt = synthetic_speaker_identity_eval.delete().where(
            synthetic_speaker_identity_eval.c.meeting_id.in_(meeting_ids)
        )
    else:
        stmt = synthetic_speaker_identity_eval.delete()
    deleted = session.execute(stmt).rowcount or 0
    session.commit()
    return deleted


def local_speaker_texts(meeting: dict[str, Any]) -> list[dict[str, Any]]:
    speakers = meeting.get("speakers") or []
    segments = meeting.get("transcript_segments") or []
    if not isinstance(speakers, list):
        speakers = []
    if not isinstance(segments, list):
        segments = []

    segment_texts: dict[str, list[str]] = defaultdict(list)
    for segment in segments:
        if not isinstance(segment, dict):
            continue
        speaker_id = str(segment.get("speaker_id") or "").strip()
        text = str(segment.get("text") or "").strip()
        if speaker_id and text:
            segment_texts[speaker_id].append(text)

    local_speakers = []
    for speaker in speakers:
        if not isinstance(speaker, dict):
            continue
        speaker_id = str(speaker.get("speaker_id") or "").strip()
        if not speaker_id:
            continue
        display_name = str(speaker.get("display_name") or speaker.get("speaker_name") or "").strip()
        role = str(speaker.get("role") or "").strip()
        transcript_text = "\n".join(segment_texts.get(speaker_id, []))
        representation = "\n".join(
            [
                f"Displayed name: {display_name}",
                f"Role: {role}",
                "Transcript segments:",
                transcript_text,
            ]
        )
        local_speakers.append(
            {
                "local_speaker_id": speaker_id,
                "local_speaker_name": display_name or None,
                "role": role,
                "text": representation,
            }
        )
    return local_speakers


def top_matches(
    local_embedding: list[float] | None,
    profiles: list[dict[str, Any]],
    top_k: int,
) -> list[tuple[str, float]]:
    if local_embedding is None:
        return []
    scored = []
    for profile in profiles:
        profile_embedding = profile.get("embedding")
        if not isinstance(profile_embedding, list):
            continue
        score = cosine_similarity(local_embedding, [float(value) for value in profile_embedding])
        if score is not None:
            scored.append((str(profile["speaker_code"]), score))
    scored.sort(key=lambda item: item[1], reverse=True)
    return scored[:top_k]


def match_status(expected: str | None, predicted: str | None) -> str:
    if not expected or not predicted:
        return "unknown"
    return "correct" if expected == predicted else "incorrect"


def insert_eval_row(
    session: Session,
    *,
    meeting_id: uuid.UUID,
    local_speaker: dict[str, Any],
    expected: str | None,
    predicted: str | None,
    score: float | None,
    embedding_model: str,
) -> None:
    session.execute(
        synthetic_speaker_identity_eval.insert().values(
            meeting_id=meeting_id,
            local_speaker_id=local_speaker["local_speaker_id"],
            local_speaker_name=local_speaker["local_speaker_name"],
            predicted_speaker_code=predicted,
            expected_speaker_code=expected,
            similarity_score=score,
            embedding_model=embedding_model,
            match_status=match_status(expected, predicted),
        )
    )


def evaluate(session: Session, args: argparse.Namespace) -> None:
    meeting_id = parse_meeting_id(args.meeting_id)
    if args.reset_results:
        deleted = reset_results(session, meeting_id=meeting_id, run_id=args.run_id)
        LOGGER.info("Deleted %d prior speaker identity eval rows.", deleted)

    profiles = load_profiles(session, args.embedding_model)
    meetings = load_meetings(session, meeting_id=meeting_id, run_id=args.run_id, limit=args.limit)
    LOGGER.info("Loaded %d meetings for speaker identity evaluation.", len(meetings))
    name_to_code = expected_code_by_name()

    inserted = 0
    correct = 0
    incorrect = 0
    unknown = 0
    for meeting in meetings:
        local_speakers = local_speaker_texts(meeting)
        if not local_speakers:
            LOGGER.warning("Meeting %s has no local speakers; skipping.", meeting["id"])
            continue
        local_embeddings = embed_texts_safely([speaker["text"] for speaker in local_speakers], args.embedding_model)
        for local_speaker, local_embedding in zip(local_speakers, local_embeddings):
            matches = top_matches(local_embedding, profiles, args.top_k)
            predicted = matches[0][0] if matches else None
            score = matches[0][1] if matches else None
            expected = name_to_code.get(normalize_name(local_speaker["local_speaker_name"]))
            status = match_status(expected, predicted)
            if status == "correct":
                correct += 1
            elif status == "incorrect":
                incorrect += 1
            else:
                unknown += 1
            if matches:
                LOGGER.info(
                    "meeting=%s local=%s expected=%s top%d=%s",
                    meeting["id"],
                    local_speaker["local_speaker_id"],
                    expected,
                    args.top_k,
                    ", ".join(f"{code}:{score:.4f}" for code, score in matches),
                )
            insert_eval_row(
                session,
                meeting_id=meeting["id"],
                local_speaker=local_speaker,
                expected=expected,
                predicted=predicted,
                score=score,
                embedding_model=args.embedding_model,
            )
            inserted += 1
    session.commit()
    LOGGER.info(
        "Inserted %d speaker identity eval rows: correct=%d incorrect=%d unknown=%d.",
        inserted,
        correct,
        incorrect,
        unknown,
    )


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s - %(message)s")
    args = parse_args()
    session = get_session(args.database_url)
    try:
        evaluate(session, args)
    finally:
        session.close()


if __name__ == "__main__":
    main()
