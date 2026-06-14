#!/usr/bin/env python3
"""Create canonical synthetic speaker profiles and optional embeddings."""

from __future__ import annotations

import argparse
import logging
import os
import sys
import urllib.parse
from pathlib import Path
from typing import Any

from dotenv import load_dotenv
from sqlalchemy import Column, DateTime, Index, MetaData, Table, Text, create_engine, text as sql_text
from sqlalchemy.dialects.postgresql import JSONB, UUID, insert
from sqlalchemy.orm import Session, sessionmaker

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

load_dotenv()

LOGGER = logging.getLogger("synthetic_speaker_embeddings")
DEFAULT_EMBEDDING_MODEL = "paraphrase-multilingual-MiniLM-L12-v2"

metadata = MetaData()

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

SPEAKERS: list[dict[str, str]] = [
    {
        "speaker_code": "aisha_rahman",
        "english_name": "Aisha Rahman",
        "arabic_name": "عائشة رحمن",
        "persona": "program chair for cross-functional delivery reviews",
        "language_preference": "English with occasional Arabic phrases for stakeholder alignment",
        "speaking_style": "structured, concise, and action-oriented; frequently clarifies owners, dates, and dependencies",
    },
    {
        "speaker_code": "omar_haddad",
        "english_name": "Omar Haddad",
        "arabic_name": "عمر حداد",
        "persona": "operations and incident response lead",
        "language_preference": "Arabic and English depending on the meeting audience",
        "speaking_style": "direct, operational, and focused on risk, escalation paths, and service levels",
    },
    {
        "speaker_code": "fatima_al_nouri",
        "english_name": "Fatima Al Nouri",
        "arabic_name": "فاطمة النوري",
        "persona": "compliance and governance specialist",
        "language_preference": "Arabic-first in local governance meetings, English for formal reporting",
        "speaking_style": "careful, policy-aware, and precise about audit evidence, controls, and approvals",
    },
    {
        "speaker_code": "khalid_mansour",
        "english_name": "Khalid Mansour",
        "arabic_name": "خالد منصور",
        "persona": "finance lead for budget and procurement reviews",
        "language_preference": "English for numeric summaries with Arabic clarification when needed",
        "speaking_style": "measured and analytical; emphasizes forecasts, savings targets, and funding gaps",
    },
    {
        "speaker_code": "sara_khan",
        "english_name": "Sara Khan",
        "arabic_name": "سارة خان",
        "persona": "product and customer support lead",
        "language_preference": "English with simple explanations for mixed technical and business audiences",
        "speaking_style": "empathetic and pragmatic; connects customer pain points to roadmap tradeoffs",
    },
    {
        "speaker_code": "rohan_mehta",
        "english_name": "Rohan Mehta",
        "arabic_name": "روهان ميهتا",
        "persona": "technical lead for platform delivery and integrations",
        "language_preference": "English for technical detail and short Arabic acknowledgements in mixed meetings",
        "speaking_style": "technical, specific, and solution-focused; discusses blockers, APIs, and deployment steps",
    },
    {
        "speaker_code": "layla_farouk",
        "english_name": "Layla Farouk",
        "arabic_name": "ليلى فاروق",
        "persona": "data steward for quality, lineage, and access controls",
        "language_preference": "Bilingual Arabic and English for data governance discussions",
        "speaking_style": "methodical and evidence-driven; asks for definitions, ownership, and data quality thresholds",
    },
    {
        "speaker_code": "david_chen",
        "english_name": "David Chen",
        "arabic_name": "ديفيد تشين",
        "persona": "vendor manager and external delivery coordinator",
        "language_preference": "English for vendor communications and executive summaries",
        "speaking_style": "diplomatic, timeline-focused, and clear about commitments, SLAs, and dependencies",
    },
    {
        "speaker_code": "mariam_yusuf",
        "english_name": "Mariam Yusuf",
        "arabic_name": "مريم يوسف",
        "persona": "risk review facilitator and business owner representative",
        "language_preference": "Arabic and English, matching stakeholder comfort",
        "speaking_style": "balanced and facilitative; frames decisions around impact, mitigations, and ownership",
    },
    {
        "speaker_code": "nikhil_rao",
        "english_name": "Nikhil Rao",
        "arabic_name": "نيخيل راو",
        "persona": "analytics lead for dashboards and KPI reporting",
        "language_preference": "English with clear summaries for non-technical stakeholders",
        "speaking_style": "quantitative and explanatory; references metrics, trends, dashboards, and anomalies",
    },
]


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Create synthetic speaker profiles and embeddings.")
    parser.add_argument("--reset", action="store_true", help="Delete existing synthetic speaker profiles first.")
    parser.add_argument("--embedding-model", default=os.getenv("EMBEDDING_MODEL", DEFAULT_EMBEDDING_MODEL))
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
    metadata.create_all(engine, tables=[synthetic_speaker_profiles])
    return sessionmaker(bind=engine)()


def build_profile_text(speaker: dict[str, str]) -> str:
    return "\n".join(
        [
            f"Speaker code: {speaker['speaker_code']}",
            f"English name: {speaker['english_name']}",
            f"Arabic name: {speaker['arabic_name']}",
            f"Likely role/persona: {speaker['persona']}",
            f"Language preference: {speaker['language_preference']}",
            f"Speaking style: {speaker['speaking_style']}",
        ]
    )


def generate_embeddings(texts: list[str], embedding_model: str) -> list[list[float] | None]:
    os.environ["EMBEDDING_MODEL"] = embedding_model
    try:
        from src.services.embeddings.embedder import embed_texts

        embeddings = embed_texts(texts)
        if len(embeddings) != len(texts):
            LOGGER.warning(
                "Embedding service returned %d vectors for %d texts; storing null embeddings.",
                len(embeddings),
                len(texts),
            )
            return [None for _ in texts]
        return [[float(value) for value in embedding] for embedding in embeddings]
    except Exception as exc:
        LOGGER.warning("Embedding service unavailable; storing null embeddings: %s", exc)
        return [None for _ in texts]


def upsert_profiles(session: Session, embedding_model: str) -> int:
    profile_texts = [build_profile_text(speaker) for speaker in SPEAKERS]
    embeddings = generate_embeddings(profile_texts, embedding_model)
    count = 0
    for speaker, profile_text, embedding in zip(SPEAKERS, profile_texts, embeddings):
        values: dict[str, Any] = {
            "speaker_code": speaker["speaker_code"],
            "english_name": speaker["english_name"],
            "arabic_name": speaker["arabic_name"],
            "canonical_profile_text": profile_text,
            "embedding": embedding,
            "embedding_model": embedding_model if embedding is not None else None,
            "updated_at": sql_text("now()"),
        }
        stmt = insert(synthetic_speaker_profiles).values(**values)
        updates = {
            "english_name": stmt.excluded.english_name,
            "arabic_name": stmt.excluded.arabic_name,
            "canonical_profile_text": stmt.excluded.canonical_profile_text,
            "embedding": stmt.excluded.embedding,
            "embedding_model": stmt.excluded.embedding_model,
            "updated_at": sql_text("now()"),
        }
        session.execute(stmt.on_conflict_do_update(index_elements=["speaker_code"], set_=updates))
        count += 1
    session.commit()
    return count


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s - %(message)s")
    args = parse_args()
    session = get_session(args.database_url)
    try:
        if args.reset:
            deleted = session.execute(synthetic_speaker_profiles.delete()).rowcount or 0
            session.commit()
            LOGGER.info("Deleted %d existing synthetic speaker profiles.", deleted)
        count = upsert_profiles(session, args.embedding_model)
        LOGGER.info("Upserted %d synthetic speaker profiles.", count)
    finally:
        session.close()


if __name__ == "__main__":
    main()
