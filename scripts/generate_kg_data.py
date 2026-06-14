#!/usr/bin/env python3
"""Generate a tiny related document/meeting dataset for the KG builder.

The script creates deterministic fixtures under:
  - kg_demo/documents/<run_id>/...
  - kg_demo/meetings/<run_id>/...

It also registers the rows in the synthetic evaluation tables and populates
asset_lineage edges so knowledge_graph_builder.py can include meeting/document
asset relationships.

Example:
  python scripts/generate_kg_data.py --overwrite

Then build the graph:
  python scripts/knowledge_graph_builder.py \
    --from-minio \
    --prefix kg_demo \
    --include-asset-lineage \
    --asset-lineage-run-id <run_id> \
    --relations cooccurrence
"""

from __future__ import annotations

import argparse
import hashlib
import io
import logging
import os
import random
import re
import sys
import urllib.parse
import uuid
from dataclasses import dataclass
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Any

from dotenv import load_dotenv
from sqlalchemy import (
    BigInteger,
    Boolean,
    Column,
    DateTime,
    Float,
    Integer,
    MetaData,
    String,
    Table,
    Text,
    UniqueConstraint,
    create_engine,
    select,
    text as sql_text,
)
from sqlalchemy.dialects.postgresql import JSONB, UUID, insert
from sqlalchemy.orm import Session, sessionmaker

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from scripts import generate_synthetic_evaluation_docs as doc_gen  # noqa: E402
from scripts import generate_synthetic_evaluation_meetings as meeting_gen  # noqa: E402
from scripts.asset_lineage_relationships import (  # noqa: E402
    infer_asset_relationship_from_text,
    relationship_type_weight,
)

load_dotenv()

LOGGER = logging.getLogger("generate_kg_data")

DEFAULT_DOMAIN = "Cybersecurity"
DEFAULT_THEME = "customer data access control remediation"
DEFAULT_MEETING_TYPE = "data_governance_review"
DEFAULT_SHARED_ENTITIES = [
    "Northstar Bank",
    "Atlas Identity Gateway",
    "Customer Data Lake",
    "SOC 2 Control AC-14",
    "Maya Patel",
    "Omar Haddad",
    "Iris Audit Console",
    "Riyadh Operations Hub",
    "Nexus Risk Register",
    "Project Helios",
    "Zara Khan",
    "Q3 2026",
]

metadata = MetaData()

asset_lineage = Table(
    "asset_lineage",
    metadata,
    Column("source_asset_type", Text, nullable=False),
    Column("source_asset_id", Text, nullable=False),
    Column("target_asset_type", Text, nullable=False),
    Column("target_asset_id", Text, nullable=False),
    Column("relationship_type", Text, nullable=False),
    Column("composite_relationship_score", Float),
    Column("evidence_confidence_score", Float),
    Column("semantic_similarity_score", Float),
    Column("cooccurrence_count", Integer),
    Column("cooccurrence_score", Float),
    Column("relationship_type_weight", Float),
    Column("context_match_score", Float),
    Column("evidence_text", Text),
    Column("evidence_source", Text),
    Column("extraction_method", Text),
    Column("extraction_model", Text),
    Column("extraction_version", Text),
    Column("properties", JSONB),
    Column("updated_at", DateTime(timezone=True)),
    UniqueConstraint(
        "source_asset_type",
        "source_asset_id",
        "target_asset_type",
        "target_asset_id",
        "relationship_type",
        name="uq_asset_lineage_edge",
    ),
)


@dataclass(frozen=True)
class GeneratedDocument:
    id: str
    key: str
    title: str
    text: str
    document_type: str


@dataclass(frozen=True)
class GeneratedMeeting:
    id: str
    key: str
    title: str
    text: str


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Generate related demo data for knowledge_graph_builder.py.")
    parser.add_argument("--domain", default=DEFAULT_DOMAIN)
    parser.add_argument("--theme", default=DEFAULT_THEME)
    parser.add_argument("--meeting-type", default=DEFAULT_MEETING_TYPE)
    parser.add_argument("--num-documents", type=int, choices=[2, 3], default=3)
    parser.add_argument("--num-meetings", type=int, choices=[2, 3], default=3)
    parser.add_argument("--language", choices=["en"], default="en")
    parser.add_argument("--bucket", default=os.getenv("MINIO_BUCKET", "enterprise-ai-docs"))
    parser.add_argument("--document-prefix", default="kg_demo/documents")
    parser.add_argument("--meeting-prefix", default="kg_demo/meetings")
    parser.add_argument("--run-id", default=None)
    parser.add_argument("--database-url", default=default_database_url())
    parser.add_argument("--minio-endpoint", default=os.getenv("MINIO_ENDPOINT", "localhost:9000"))
    parser.add_argument("--minio-access-key", default=os.getenv("MINIO_ROOT_USER", "admin"))
    parser.add_argument("--minio-secret-key", default=os.getenv("MINIO_ROOT_PASSWORD", "devpassword123"))
    parser.add_argument("--minio-secure", action="store_true")
    parser.add_argument("--model-name", default="deterministic-kg-demo")
    parser.add_argument("--seed", type=int, default=42)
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


def resolve_run_id(args: argparse.Namespace) -> str:
    return args.run_id.strip().strip("/") if args.run_id else datetime.now().strftime("run_%Y%m%d_%H%M%S")


def slugify(value: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", value.lower()).strip("-")


def sha256_text(value: str) -> str:
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


def upload_text(client: Any, bucket: str, key: str, text: str) -> int:
    payload = text.encode("utf-8")
    client.put_object(bucket, key, io.BytesIO(payload), len(payload), content_type="text/plain; charset=utf-8")
    return len(payload)


def get_session(database_url: str) -> Session:
    engine = create_engine(database_url, pool_pre_ping=True)
    doc_gen.metadata.create_all(engine)
    meeting_gen.metadata.create_all(engine)
    doc_gen.ensure_evaluation_metadata_columns(engine)
    ensure_asset_lineage_table(engine)
    return sessionmaker(bind=engine)()


def ensure_asset_lineage_table(engine: Any) -> None:
    statements = [
        """
        CREATE TABLE IF NOT EXISTS asset_lineage (
            id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
            source_asset_type TEXT NOT NULL,
            source_asset_id TEXT NOT NULL,
            target_asset_type TEXT NOT NULL,
            target_asset_id TEXT NOT NULL,
            relationship_type TEXT NOT NULL,
            composite_relationship_score DOUBLE PRECISION DEFAULT 1.0,
            evidence_confidence_score DOUBLE PRECISION,
            semantic_similarity_score DOUBLE PRECISION,
            cooccurrence_count INTEGER DEFAULT 0,
            cooccurrence_score DOUBLE PRECISION,
            relationship_type_weight DOUBLE PRECISION,
            context_match_score DOUBLE PRECISION,
            evidence_text TEXT,
            evidence_source TEXT,
            extraction_method TEXT,
            extraction_model TEXT,
            extraction_version TEXT,
            properties JSONB DEFAULT '{}'::jsonb,
            created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
            updated_at TIMESTAMPTZ NOT NULL DEFAULT now(),
            CONSTRAINT uq_asset_lineage_edge UNIQUE (
                source_asset_type,
                source_asset_id,
                target_asset_type,
                target_asset_id,
                relationship_type
            )
        )
        """,
        "CREATE INDEX IF NOT EXISTS idx_asset_lineage_source_asset ON asset_lineage(source_asset_type, source_asset_id)",
        "CREATE INDEX IF NOT EXISTS idx_asset_lineage_target_asset ON asset_lineage(target_asset_type, target_asset_id)",
        "CREATE INDEX IF NOT EXISTS idx_asset_lineage_relationship_type ON asset_lineage(relationship_type)",
        "CREATE INDEX IF NOT EXISTS idx_asset_lineage_composite_score_desc ON asset_lineage(composite_relationship_score DESC)",
        "CREATE INDEX IF NOT EXISTS idx_asset_lineage_properties ON asset_lineage USING GIN(properties)",
    ]
    with engine.begin() as connection:
        for statement in statements:
            connection.execute(sql_text(statement))


def object_key(prefix: str, run_id: str, name: str, sequence: int) -> str:
    return f"{prefix.strip('/')}/{run_id}/{sequence:02d}-{slugify(name)}.txt"


def make_document_specs(args: argparse.Namespace) -> list[doc_gen.DocumentSpec]:
    document_types = ["Policy", "Report", "Memo"][: args.num_documents]
    return [
        doc_gen.DocumentSpec(
            document_type=document_type,
            sensitivity_level="Internal",
            domain=args.domain,
            theme={"en": args.theme, "ar": args.theme},
            page_count=1,
            sequence=index,
            noise_level="clean",
        )
        for index, document_type in enumerate(document_types, start=1)
    ]


def build_document_text(spec: doc_gen.DocumentSpec, args: argparse.Namespace, entities: list[str], sequence: int) -> str:
    (
        northstar,
        gateway,
        data_lake,
        control,
        owner,
        reviewer,
        audit_console,
        operations_hub,
        risk_register,
        project,
        audit_liaison,
        quarter,
    ) = entities[:12]
    sections = [
        f"Title: {doc_gen.build_topic(spec, args.language)}",
        f"Document type: {spec.document_type}",
        f"Sensitivity level: {spec.sensitivity_level}",
        f"Domain: {args.domain}",
        "",
        f"1. Purpose",
        (
            f"{northstar} is updating the {gateway} integration with the {data_lake}. "
            f"The work supports {args.theme} and is tracked under {control}. "
            f"{owner} owns delivery evidence, while {reviewer} reviews operational readiness. "
            f"{project} links {gateway}, {data_lake}, {audit_console}, and {risk_register} for {quarter}."
        ),
        "",
        "2. Scope and Evidence",
        (
            f"The {spec.document_type.lower()} covers access recertification, privileged session logging, "
            f"and exception handling for analysts who query the {data_lake}. The expected evidence package "
            f"includes the {gateway} change record, screenshots from the approval workflow, and sign-off from "
            f"the {northstar} data governance forum. {audit_console} records approvals from {owner}, "
            f"{reviewer}, and {audit_liaison} at {operations_hub}. The evidence map ties {control} to "
            f"{risk_register} and confirms that {project} is ready for the {args.meeting_type.replace('_', ' ')}."
        ),
        "",
        "3. Controls and Follow-up",
        (
            f"Open items include mapping break-glass access to {control}, confirming that service accounts "
            f"are removed after the migration window, and preparing a short briefing for the next "
            f"{args.meeting_type.replace('_', ' ')}. Demo reference KG-DEMO-{sequence:02d} should be reused "
            f"in meeting notes and downstream knowledge graph validation. {northstar}, {operations_hub}, "
            f"{audit_console}, and {risk_register} must remain visible as named entities in the graph."
        ),
        "",
        "4. Entity Relationship Notes",
        (
            f"{owner} approved the {gateway} remediation plan for {northstar}. {reviewer} linked "
            f"{control} to {risk_register}. {audit_liaison} verified {audit_console} exports for "
            f"{data_lake}. {operations_hub} hosts the {project} readiness review for {quarter}."
        ),
    ]
    return "\n".join(sections).strip() + "\n"


def build_gold_metadata(spec: doc_gen.DocumentSpec, args: argparse.Namespace, text: str, entities: list[str]) -> dict[str, Any]:
    return {
        "gold_entities": entities,
        "gold_keywords": [
            args.theme,
            args.domain,
            spec.document_type,
            "access recertification",
            "privileged session logging",
            "data governance",
            "asset lineage",
            "knowledge graph validation",
            "audit evidence",
            "risk register mapping",
        ],
        "gold_summary": (
            f"This internal {spec.document_type.lower()} describes {args.theme} in the "
            f"{args.domain.lower()} domain. It names the same systems, people, and control "
            "references used in the related meeting transcripts so KG entity extraction and "
            "asset lineage can be validated together."
        ),
    }


def create_documents(
    *,
    session: Session,
    minio_client: Any,
    args: argparse.Namespace,
    run_id: str,
    entities: list[str],
) -> list[GeneratedDocument]:
    generated: list[GeneratedDocument] = []
    for sequence, spec in enumerate(make_document_specs(args), start=1):
        title = f"{spec.document_type} - {args.theme}"
        key = object_key(args.document_prefix, run_id, title, sequence)
        text = build_document_text(spec, args, entities, sequence)
        if args.dry_run:
            LOGGER.info("DRY RUN document | %s", key)
            generated.append(GeneratedDocument("", key, title, text, spec.document_type))
            continue
        if not args.overwrite and doc_gen.row_exists(session, key):
            LOGGER.info("Skipping existing document row: %s", key)
        else:
            file_size = upload_text(minio_client, args.bucket, key, text)
            doc_gen.upsert_metadata(
                session,
                bucket=args.bucket,
                key=key,
                spec=spec,
                file_size_bytes=file_size,
                content_hash=sha256_text(text),
                model_name=args.model_name,
                language=args.language,
                run_id=run_id,
                noise_profile={"noise_level": "clean", "english_mix_ratio": doc_gen.english_mix_ratio(text)},
                gold_metadata=build_gold_metadata(spec, args, text, entities),
            )
            session.commit()
            LOGGER.info("Stored document: %s", key)
        doc_id = select_document_id(session, key)
        generated.append(GeneratedDocument(doc_id, key, title, text, spec.document_type))
    return generated


def select_document_id(session: Session, key: str) -> str:
    row = session.execute(
        select(doc_gen.sample_docs_for_evaluation.c.id).where(doc_gen.sample_docs_for_evaluation.c.minio_key == key)
    ).first()
    if row is None:
        raise RuntimeError(f"Document metadata row not found for {key}")
    return str(row[0])


def make_speakers(entities: list[str]) -> list[dict[str, str]]:
    return [
        {"speaker_id": "S01", "display_name": entities[4], "role": "Data Governance Lead"},
        {"speaker_id": "S02", "display_name": entities[5], "role": "Security Engineering Manager"},
        {"speaker_id": "S03", "display_name": entities[10], "role": "Audit Liaison"},
    ]


def build_meeting_data(
    *,
    args: argparse.Namespace,
    entities: list[str],
    documents: list[GeneratedDocument],
    sequence: int,
    meeting_date: date,
) -> dict[str, Any]:
    (
        northstar,
        gateway,
        data_lake,
        control,
        owner,
        reviewer,
        audit_console,
        operations_hub,
        risk_register,
        project,
        audit_liaison,
        quarter,
    ) = entities[:12]
    speakers = make_speakers(entities)
    related_doc = documents[(sequence - 1) % len(documents)]
    title = f"{args.meeting_type.replace('_', ' ').title()} - {args.theme} {sequence}"
    segments = [
        {
            "speaker_id": "S01",
            "speaker_name": owner,
            "start_time_ms": 0,
            "end_time_ms": 15000,
            "text": (
                f"Today we are reviewing the {related_doc.document_type} for {northstar}. "
                f"The main topic is {args.theme}, especially the {gateway} connection to the {data_lake}. "
                f"{project}, {control}, and {risk_register} should appear together in the demo graph."
            ),
        },
        {
            "speaker_id": "S02",
            "speaker_name": reviewer,
            "start_time_ms": 15000,
            "end_time_ms": 31000,
            "text": (
                f"I checked the evidence for {control}. The {gateway} approval trail is present, "
                f"but the service account cleanup needs a final owner before we close KG-DEMO-{sequence:02d}. "
                f"{audit_console} shows {owner}, {reviewer}, and {audit_liaison} approvals for {quarter}."
            ),
        },
        {
            "speaker_id": "S03",
            "speaker_name": audit_liaison,
            "start_time_ms": 31000,
            "end_time_ms": 47000,
            "text": (
                f"Please attach the {related_doc.document_type} to the audit package and reference "
                f"{northstar}, {data_lake}, and {control} in the knowledge graph demo notes. "
                f"{operations_hub} will host the walkthrough of {gateway}, {audit_console}, and {risk_register}."
            ),
        },
        {
            "speaker_id": "S01",
            "speaker_name": owner,
            "start_time_ms": 47000,
            "end_time_ms": 62000,
            "text": (
                f"Decision: we will mark the {related_doc.document_type} as reviewed and create a follow-up "
                f"action for {reviewer} to verify the {gateway} service accounts by {meeting_date + timedelta(days=7)}."
            ),
        },
        {
            "speaker_id": "S02",
            "speaker_name": reviewer,
            "start_time_ms": 62000,
            "end_time_ms": 78000,
            "text": (
                f"For lineage, link this meeting to all three generated documents because {northstar}, "
                f"{gateway}, {data_lake}, {control}, {audit_console}, and {project} are shared evidence anchors."
            ),
        },
        {
            "speaker_id": "S03",
            "speaker_name": audit_liaison,
            "start_time_ms": 78000,
            "end_time_ms": 94000,
            "text": (
                f"Open question: should {risk_register} include a separate entry for {operations_hub} "
                f"or should {project} keep the exception under {control} for {quarter}?"
            ),
        },
    ]
    return {
        "meeting_title": title,
        "meeting_type": args.meeting_type,
        "language": args.language,
        "duration_minutes": 8,
        "speakers": speakers,
        "transcript_segments": segments,
        "gold_summary": (
            f"The meeting reviewed the related {related_doc.document_type.lower()} for {northstar}. "
            f"Participants discussed {gateway}, {data_lake}, {control}, {audit_console}, and "
            f"{risk_register}, then agreed that service account cleanup remains the main follow-up."
        ),
        "gold_decisions": [
            {
                "decision": f"Mark the {related_doc.document_type} as reviewed for the KG demo evidence package.",
                "made_by": "S01",
                "source_quote": f"Decision: we will mark the {related_doc.document_type} as reviewed",
                "confidence": "high",
            }
        ],
        "gold_action_items": [
            {
                "title": f"Verify {gateway} service account cleanup",
                "description": f"{reviewer} will verify cleanup evidence for {control} in {audit_console}.",
                "assigned_to": "S02",
                "assigned_name": reviewer,
                "due_date": str(meeting_date + timedelta(days=7)),
                "priority": "high",
                "source_quote": f"verify the {gateway} service accounts",
            }
        ],
        "gold_open_questions": [
            {
                "question": f"Should {risk_register} include a separate entry for {operations_hub}?",
                "owner": "S03",
                "source_quote": f"should {risk_register} include a separate entry for {operations_hub}",
            }
        ],
    }


def create_meetings(
    *,
    session: Session,
    minio_client: Any,
    args: argparse.Namespace,
    run_id: str,
    entities: list[str],
    documents: list[GeneratedDocument],
) -> list[GeneratedMeeting]:
    generated: list[GeneratedMeeting] = []
    meeting_date = date.today()
    for sequence in range(1, args.num_meetings + 1):
        data = build_meeting_data(
            args=args,
            entities=entities,
            documents=documents,
            sequence=sequence,
            meeting_date=meeting_date,
        )
        title = data["meeting_title"]
        key = object_key(args.meeting_prefix, run_id, title, sequence)
        transcript_text = meeting_gen.render_transcript_text(data)
        if args.dry_run:
            LOGGER.info("DRY RUN meeting | %s", key)
            generated.append(GeneratedMeeting("", key, title, transcript_text))
            continue
        if not args.overwrite and meeting_gen.row_exists(session, key):
            LOGGER.info("Skipping existing meeting row: %s", key)
        else:
            file_size = upload_text(minio_client, args.bucket, key, transcript_text)
            meeting_gen.upsert_metadata(
                session,
                bucket=args.bucket,
                key=key,
                data=data,
                run_id=run_id,
                model_name=args.model_name,
                prompt_version="kg_demo_deterministic_v1",
                noise_level="clean",
                noise_profile=meeting_gen.build_noise_profile("clean", args.language),
                file_size_bytes=file_size,
                content_hash=sha256_text(transcript_text),
            )
            session.commit()
            LOGGER.info("Stored meeting: %s", key)
        meeting_id = select_meeting_id(session, key)
        generated.append(GeneratedMeeting(meeting_id, key, title, transcript_text))
    return generated


def select_meeting_id(session: Session, key: str) -> str:
    row = session.execute(
        select(meeting_gen.sample_meetings_for_evaluation.c.id).where(
            meeting_gen.sample_meetings_for_evaluation.c.minio_key == key
        )
    ).first()
    if row is None:
        raise RuntimeError(f"Meeting metadata row not found for {key}")
    return str(row[0])


def upsert_lineage(session: Session, row: dict[str, Any]) -> None:
    statement = insert(asset_lineage).values(**row)
    updates = {
        column.name: statement.excluded[column.name]
        for column in asset_lineage.columns
        if column.name
        not in {
            "source_asset_type",
            "source_asset_id",
            "target_asset_type",
            "target_asset_id",
            "relationship_type",
        }
    }
    session.execute(statement.on_conflict_do_update(constraint="uq_asset_lineage_edge", set_=updates))


def populate_lineage(
    *,
    session: Session,
    args: argparse.Namespace,
    run_id: str,
    entities: list[str],
    documents: list[GeneratedDocument],
    meetings: list[GeneratedMeeting],
) -> int:
    if args.dry_run:
        planned = len(documents) * len(meetings)
        LOGGER.info("DRY RUN lineage edges | planned=%d", planned)
        return planned

    inserted = 0
    now = datetime.now(timezone.utc)
    for meeting_index, meeting in enumerate(meetings):
        for document_index, document in enumerate(documents):
            relationship_type = infer_asset_relationship_from_text(
                f"{meeting.title}\n{document.title}\n{meeting.text}\n{document.text}",
                fallback="discussed",
            )
            weight = relationship_type_weight(relationship_type)
            distance = abs(meeting_index - document_index)
            semantic_score = round(max(0.70, 0.96 - 0.05 * distance - 0.01 * document_index), 6)
            context_score = round(max(0.70, 0.94 - 0.04 * distance - 0.015 * meeting_index), 6)
            confidence_score = round(max(0.70, 0.97 - 0.025 * distance - 0.01 * (meeting_index + document_index)), 6)
            cooccurrence_score = round(max(0.70, 0.92 - 0.03 * distance), 6)
            composite_score = round(
                min(1.0, 0.50 * semantic_score + 0.25 * context_score + 0.15 * weight + 0.10 * confidence_score),
                6,
            )
            row = {
                "source_asset_type": "meeting",
                "source_asset_id": meeting.id,
                "target_asset_type": "document",
                "target_asset_id": document.id,
                "relationship_type": relationship_type,
                "composite_relationship_score": composite_score,
                "evidence_confidence_score": confidence_score,
                "semantic_similarity_score": semantic_score,
                "cooccurrence_count": len(entities),
                "cooccurrence_score": cooccurrence_score,
                "relationship_type_weight": weight,
                "context_match_score": context_score,
                "evidence_text": (
                    f"The meeting and document both mention {', '.join(entities[:4])}; "
                    f"meeting title '{meeting.title}' is aligned to document '{document.title}'."
                ),
                "evidence_source": "deterministic_kg_demo_generator",
                "extraction_method": "seeded_shared_entities",
                "extraction_model": args.model_name,
                "extraction_version": "kg_demo_deterministic_v1",
                "properties": {
                    "run_id": run_id,
                    "domain": args.domain,
                    "theme": args.theme,
                    "meeting_type": args.meeting_type,
                    "document_minio_key": document.key,
                    "meeting_minio_key": meeting.key,
                    "document_title": document.title,
                    "meeting_title": meeting.title,
                    "shared_entities": entities,
                    "demo_prefix": "kg_demo",
                },
                "updated_at": now,
            }
            upsert_lineage(session, row)
            inserted += 1
    session.commit()
    return inserted


def related_entities(args: argparse.Namespace, rng: random.Random) -> list[str]:
    entities = list(DEFAULT_SHARED_ENTITIES)
    if args.domain.casefold() != DEFAULT_DOMAIN.casefold():
        entities[0] = f"{slugify(args.domain).replace('-', ' ').title()} Authority"
    if "vendor" in args.theme.casefold():
        entities[1] = "HelioWorks Vendor Portal"
    return entities


def main() -> int:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    args = parse_args()
    rng = random.Random(args.seed)
    run_id = resolve_run_id(args)
    entities = related_entities(args, rng)

    LOGGER.info(
        "KG demo generation | run_id=%s | domain=%s | theme=%s | meeting_type=%s | docs=%d | meetings=%d",
        run_id,
        args.domain,
        args.theme,
        args.meeting_type,
        args.num_documents,
        args.num_meetings,
    )

    if args.dry_run:
        minio_client = None
    else:
        minio_client = doc_gen.get_minio_client(args)
        doc_gen.ensure_bucket(minio_client, args.bucket)

    session = None if args.dry_run else get_session(args.database_url)
    try:
        documents = create_documents(
            session=session,
            minio_client=minio_client,
            args=args,
            run_id=run_id,
            entities=entities,
        )
        meetings = create_meetings(
            session=session,
            minio_client=minio_client,
            args=args,
            run_id=run_id,
            entities=entities,
            documents=documents,
        )
        lineage_count = populate_lineage(
            session=session,
            args=args,
            run_id=run_id,
            entities=entities,
            documents=documents,
            meetings=meetings,
        )
    except Exception:
        if session is not None:
            session.rollback()
        raise
    finally:
        if session is not None:
            session.close()

    document_prefix = f"{args.document_prefix.rstrip('/')}/{run_id}"
    meeting_prefix = f"{args.meeting_prefix.rstrip('/')}/{run_id}"
    LOGGER.info("Done. Documents=%d Meetings=%d Lineage edges=%d", len(documents), len(meetings), lineage_count)
    LOGGER.info("Document prefix: %s", document_prefix)
    LOGGER.info("Meeting prefix: %s", meeting_prefix)
    print("\nNext commands:")
    print(
        "  python scripts/knowledge_graph_builder.py "
        "--from-minio --prefix kg_demo "
        f"--include-asset-lineage --asset-lineage-run-id {run_id} "
        "--relations cooccurrence"
    )
    print(
        "  python scripts/populate_asset_lineage.py "
        f"--document-prefix {document_prefix} "
        f"--meeting-prefix {meeting_prefix} "
        "--skip-llm"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
