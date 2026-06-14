"""SQLAlchemy ORM models — mirrors the Postgres schema in infra/docker/postgres/."""

import uuid
from datetime import datetime
from typing import List, Optional

from sqlalchemy import (
    BigInteger, Boolean, CheckConstraint, Date, DateTime, ForeignKey,
    Float, Index, Integer, String, Text, UniqueConstraint, func,
)
from sqlalchemy.dialects.postgresql import ARRAY, JSONB, UUID
from sqlalchemy.orm import Mapped, mapped_column, relationship

from src.data.relational.database import Base


# ---------------------------------------------------------------------------
# RBAC core
# ---------------------------------------------------------------------------

class User(Base):
    __tablename__ = "users"

    user_id:     Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True)
    username:    Mapped[str]       = mapped_column(String, nullable=False, unique=True)
    email:       Mapped[str]       = mapped_column(String, nullable=False, unique=True)
    department:  Mapped[Optional[str]] = mapped_column(String)
    is_active:     Mapped[bool]         = mapped_column(Boolean, nullable=False, default=True)
    is_superuser:  Mapped[bool]         = mapped_column(Boolean, nullable=False, default=False)
    password_hash: Mapped[Optional[str]] = mapped_column(String)
    created_at:    Mapped[datetime]     = mapped_column(DateTime(timezone=True), server_default=func.now())

    memberships: Mapped[List["UserGroupMembership"]] = relationship(back_populates="user")
    events:      Mapped[List["DocumentEvent"]]       = relationship(back_populates="user")


class Group(Base):
    __tablename__ = "groups"

    group_id:    Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True)
    group_name:  Mapped[str]       = mapped_column(String, nullable=False, unique=True)
    description: Mapped[Optional[str]] = mapped_column(Text)
    created_at:  Mapped[datetime]  = mapped_column(DateTime(timezone=True), server_default=func.now())

    memberships: Mapped[List["UserGroupMembership"]] = relationship(back_populates="group")


class UserGroupMembership(Base):
    __tablename__ = "user_group_memberships"

    user_id:    Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("users.user_id",  ondelete="CASCADE"), primary_key=True)
    group_id:   Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("groups.group_id", ondelete="CASCADE"), primary_key=True)
    granted_at: Mapped[datetime]  = mapped_column(DateTime(timezone=True), server_default=func.now())

    user:  Mapped["User"]  = relationship(back_populates="memberships")
    group: Mapped["Group"] = relationship(back_populates="memberships")


# ---------------------------------------------------------------------------
# Collections and Documents
# ---------------------------------------------------------------------------

class Collection(Base):
    __tablename__ = "collections"

    collection_id: Mapped[uuid.UUID]   = mapped_column(UUID(as_uuid=True), primary_key=True)
    name:          Mapped[str]         = mapped_column(String, nullable=False, unique=True)
    description:   Mapped[Optional[str]] = mapped_column(Text)
    tags:          Mapped[List[str]]   = mapped_column(ARRAY(String), default=list)
    created_at:    Mapped[datetime]    = mapped_column(DateTime(timezone=True), server_default=func.now())

    documents:         Mapped[List["Document"]]        = relationship(back_populates="collection")
    collection_access: Mapped[List["CollectionAccess"]] = relationship(back_populates="collection")


class Document(Base):
    __tablename__ = "documents"
    __table_args__ = (
        CheckConstraint(
            "sensitivity_level IN ('public', 'internal', 'confidential', 'restricted')",
            name="chk_doc_sensitivity",
        ),
        Index("idx_documents_doc_type", "doc_type"),
        Index("idx_documents_sensitivity", "sensitivity_level"),
    )

    doc_id:                Mapped[uuid.UUID]      = mapped_column(UUID(as_uuid=True), primary_key=True)
    title:                 Mapped[str]            = mapped_column(String, nullable=False)
    collection_id:         Mapped[Optional[uuid.UUID]] = mapped_column(UUID(as_uuid=True), ForeignKey("collections.collection_id", ondelete="SET NULL"))
    department:            Mapped[Optional[str]]  = mapped_column(String)
    tags:                  Mapped[List[str]]      = mapped_column(ARRAY(String), default=list)
    minio_key:             Mapped[Optional[str]]  = mapped_column(String, unique=True)
    file_size_bytes:       Mapped[Optional[int]]  = mapped_column(BigInteger)
    mime_type:             Mapped[Optional[str]]  = mapped_column(String)
    language:              Mapped[Optional[str]]  = mapped_column(String, default="en")
    is_active:             Mapped[bool]           = mapped_column(Boolean, nullable=False, default=True)
    created_at:            Mapped[datetime]       = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at:            Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))
    # E-Library Phase 1
    doc_type:              Mapped[Optional[str]]  = mapped_column(String)
    brief_summary:         Mapped[Optional[str]]  = mapped_column(Text)
    keywords:              Mapped[List[str]]      = mapped_column(ARRAY(String), default=list)
    entities:              Mapped[List[str]]      = mapped_column(ARRAY(String), default=list)
    content_hash:          Mapped[Optional[str]]  = mapped_column(String, index=True)
    sensitivity_level:     Mapped[str]            = mapped_column(String, nullable=False, default="internal")
    retention_expiry_date: Mapped[Optional[datetime]] = mapped_column(Date)

    collection:     Mapped[Optional["Collection"]]    = relationship(back_populates="documents")
    document_access: Mapped[List["DocumentAccess"]]   = relationship(back_populates="document")
    pipeline_runs:   Mapped[List["DocumentPipelineRun"]] = relationship(back_populates="document")
    events:          Mapped[List["DocumentEvent"]]    = relationship(back_populates="document")


# ---------------------------------------------------------------------------
# Access control
# ---------------------------------------------------------------------------

class DocumentAccess(Base):
    __tablename__ = "document_access"
    __table_args__ = (
        CheckConstraint(
            "(user_id IS NOT NULL AND group_id IS NULL) OR (user_id IS NULL AND group_id IS NOT NULL)",
            name="chk_da_principal",
        ),
        UniqueConstraint("doc_id", "user_id",  name="uq_da_doc_user"),
        UniqueConstraint("doc_id", "group_id", name="uq_da_doc_group"),
    )

    access_id:  Mapped[uuid.UUID]      = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    doc_id:     Mapped[uuid.UUID]      = mapped_column(UUID(as_uuid=True), ForeignKey("documents.doc_id", ondelete="CASCADE"), nullable=False)
    user_id:    Mapped[Optional[uuid.UUID]] = mapped_column(UUID(as_uuid=True), ForeignKey("users.user_id",   ondelete="CASCADE"))
    group_id:   Mapped[Optional[uuid.UUID]] = mapped_column(UUID(as_uuid=True), ForeignKey("groups.group_id", ondelete="CASCADE"))
    granted_at: Mapped[datetime]       = mapped_column(DateTime(timezone=True), server_default=func.now())

    document: Mapped["Document"] = relationship(back_populates="document_access")


class CollectionAccess(Base):
    __tablename__ = "collection_access"
    __table_args__ = (
        CheckConstraint(
            "(user_id IS NOT NULL AND group_id IS NULL) OR (user_id IS NULL AND group_id IS NOT NULL)",
            name="chk_ca_principal",
        ),
        UniqueConstraint("collection_id", "user_id",  name="uq_ca_col_user"),
        UniqueConstraint("collection_id", "group_id", name="uq_ca_col_group"),
    )

    access_id:     Mapped[uuid.UUID]      = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    collection_id: Mapped[uuid.UUID]      = mapped_column(UUID(as_uuid=True), ForeignKey("collections.collection_id", ondelete="CASCADE"), nullable=False)
    user_id:       Mapped[Optional[uuid.UUID]] = mapped_column(UUID(as_uuid=True), ForeignKey("users.user_id",   ondelete="CASCADE"))
    group_id:      Mapped[Optional[uuid.UUID]] = mapped_column(UUID(as_uuid=True), ForeignKey("groups.group_id", ondelete="CASCADE"))
    granted_at:    Mapped[datetime]       = mapped_column(DateTime(timezone=True), server_default=func.now())

    collection: Mapped["Collection"] = relationship(back_populates="collection_access")


# ---------------------------------------------------------------------------
# Document tracking
# ---------------------------------------------------------------------------

class DocumentPipelineRun(Base):
    __tablename__ = "document_pipeline_runs"
    __table_args__ = (
        CheckConstraint("status IN ('pending','processing','completed','failed')", name="chk_run_status"),
    )

    run_id:           Mapped[uuid.UUID]      = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    doc_id:           Mapped[Optional[uuid.UUID]] = mapped_column(UUID(as_uuid=True), ForeignKey("documents.doc_id", ondelete="SET NULL"))
    minio_key:        Mapped[str]            = mapped_column(String, nullable=False)
    status:           Mapped[str]            = mapped_column(String, nullable=False, default="pending")
    chunks_extracted: Mapped[Optional[int]]  = mapped_column(Integer)
    chunks_indexed:   Mapped[Optional[int]]  = mapped_column(Integer)
    error_message:    Mapped[Optional[str]]  = mapped_column(Text)
    started_at:       Mapped[datetime]       = mapped_column(DateTime(timezone=True), server_default=func.now())
    completed_at:     Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))

    document: Mapped[Optional["Document"]] = relationship(back_populates="pipeline_runs")


class DocumentEvent(Base):
    __tablename__ = "document_events"

    event_id:        Mapped[uuid.UUID]      = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    doc_id:          Mapped[Optional[uuid.UUID]] = mapped_column(UUID(as_uuid=True), ForeignKey("documents.doc_id", ondelete="SET NULL"))
    user_id:         Mapped[Optional[uuid.UUID]] = mapped_column(UUID(as_uuid=True), ForeignKey("users.user_id",    ondelete="SET NULL"))
    event_type:      Mapped[str]            = mapped_column(String, nullable=False)
    event_metadata:  Mapped[dict]           = mapped_column("metadata", JSONB, nullable=False, default=dict)
    created_at:      Mapped[datetime]       = mapped_column(DateTime(timezone=True), server_default=func.now())

    document: Mapped[Optional["Document"]] = relationship(back_populates="events")
    user:     Mapped[Optional["User"]]     = relationship(back_populates="events")


# ---------------------------------------------------------------------------
# E-Library — Compliance & Retention
# ---------------------------------------------------------------------------

class RetentionPolicy(Base):
    __tablename__ = "retention_policies"

    policy_id:         Mapped[uuid.UUID]   = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    policy_name:       Mapped[str]         = mapped_column(Text, nullable=False, unique=True)
    description:       Mapped[Optional[str]] = mapped_column(Text)
    retention_days:    Mapped[int]         = mapped_column(Integer, nullable=False)
    applicable_types:  Mapped[List[str]]   = mapped_column(ARRAY(String), default=list)
    sensitivity_levels: Mapped[List[str]]  = mapped_column(ARRAY(String), default=list)
    auto_apply:        Mapped[bool]        = mapped_column(Boolean, nullable=False, default=True)
    created_at:        Mapped[datetime]    = mapped_column(DateTime(timezone=True), server_default=func.now())

    document_retentions: Mapped[List["DocumentRetention"]] = relationship(back_populates="policy")


class DocumentRetention(Base):
    __tablename__ = "document_retention"

    id:            Mapped[uuid.UUID]   = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    doc_id:        Mapped[uuid.UUID]   = mapped_column(UUID(as_uuid=True), ForeignKey("documents.doc_id", ondelete="CASCADE"), nullable=False, unique=True)
    policy_id:     Mapped[uuid.UUID]   = mapped_column(UUID(as_uuid=True), ForeignKey("retention_policies.policy_id", ondelete="RESTRICT"), nullable=False)
    applied_at:    Mapped[datetime]    = mapped_column(DateTime(timezone=True), server_default=func.now())
    expiry_date:   Mapped[Optional[datetime]] = mapped_column(Date)
    disposal_date: Mapped[Optional[datetime]] = mapped_column(Date)

    policy: Mapped["RetentionPolicy"] = relationship(back_populates="document_retentions")


# ---------------------------------------------------------------------------
# Meeting Intelligence
# ---------------------------------------------------------------------------

class Meeting(Base):
    __tablename__ = "meetings"
    __table_args__ = (
        CheckConstraint("status IN ('pending','processing','completed','failed')", name="chk_meeting_status"),
    )

    meeting_id:       Mapped[uuid.UUID]         = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    title:            Mapped[str]               = mapped_column(Text, nullable=False)
    organizer_id:     Mapped[Optional[uuid.UUID]] = mapped_column(UUID(as_uuid=True), ForeignKey("users.user_id", ondelete="SET NULL"))
    platform:         Mapped[Optional[str]]     = mapped_column(String(50))
    scheduled_start:  Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))
    scheduled_end:    Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))
    actual_start:     Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))
    actual_end:       Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))
    duration_seconds: Mapped[Optional[int]]     = mapped_column(Integer)
    status:           Mapped[str]               = mapped_column(String(50), nullable=False, default="pending")
    language:         Mapped[str]               = mapped_column(String(10), nullable=False, default="en")
    minio_key:        Mapped[Optional[str]]     = mapped_column(Text)
    file_size_bytes:  Mapped[Optional[int]]     = mapped_column(BigInteger)
    created_at:       Mapped[datetime]          = mapped_column(DateTime(timezone=True), server_default=func.now())

    participants: Mapped[List["MeetingParticipant"]] = relationship(back_populates="meeting")
    transcripts:  Mapped[List["Transcript"]]         = relationship(back_populates="meeting")
    summaries:    Mapped[List["MeetingSummary"]]      = relationship(back_populates="meeting")
    action_items: Mapped[List["ActionItem"]]          = relationship(back_populates="meeting")


class MeetingParticipant(Base):
    __tablename__ = "meeting_participants"
    __table_args__ = (
        CheckConstraint("role IN ('organizer','presenter','attendee')", name="chk_participant_role"),
    )

    participant_id: Mapped[uuid.UUID]         = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    meeting_id:     Mapped[uuid.UUID]         = mapped_column(UUID(as_uuid=True), ForeignKey("meetings.meeting_id", ondelete="CASCADE"), nullable=False)
    user_id:        Mapped[Optional[uuid.UUID]] = mapped_column(UUID(as_uuid=True), ForeignKey("users.user_id", ondelete="SET NULL"))
    display_name:   Mapped[str]               = mapped_column(Text, nullable=False)
    role:           Mapped[str]               = mapped_column(String(50), nullable=False, default="attendee")
    joined_at:      Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))
    left_at:        Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))

    meeting: Mapped["Meeting"] = relationship(back_populates="participants")


class Transcript(Base):
    __tablename__ = "transcripts"

    transcript_id:       Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    meeting_id:          Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("meetings.meeting_id", ondelete="CASCADE"), nullable=False)
    full_text:           Mapped[str]       = mapped_column(Text, nullable=False)
    word_count:          Mapped[Optional[int]]   = mapped_column(Integer)
    transcription_model: Mapped[str]       = mapped_column(String(100), nullable=False)
    language:            Mapped[str]       = mapped_column(String(10), nullable=False, default="en")
    confidence_avg:      Mapped[Optional[float]]  = mapped_column(Float)
    created_at:          Mapped[datetime]  = mapped_column(DateTime(timezone=True), server_default=func.now())

    meeting:  Mapped["Meeting"]              = relationship(back_populates="transcripts")
    segments: Mapped[List["TranscriptSegment"]] = relationship(back_populates="transcript")


class TranscriptSegment(Base):
    __tablename__ = "transcript_segments"

    segment_id:      Mapped[uuid.UUID]         = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    transcript_id:   Mapped[uuid.UUID]         = mapped_column(UUID(as_uuid=True), ForeignKey("transcripts.transcript_id", ondelete="CASCADE"), nullable=False)
    meeting_id:      Mapped[uuid.UUID]         = mapped_column(UUID(as_uuid=True), ForeignKey("meetings.meeting_id",    ondelete="CASCADE"), nullable=False)
    speaker_label:   Mapped[str]               = mapped_column(String(100), nullable=False)
    speaker_user_id: Mapped[Optional[uuid.UUID]] = mapped_column(UUID(as_uuid=True), ForeignKey("users.user_id", ondelete="SET NULL"))
    start_time_ms:   Mapped[int]               = mapped_column(Integer, nullable=False)
    end_time_ms:     Mapped[int]               = mapped_column(Integer, nullable=False)
    text:            Mapped[str]               = mapped_column(Text, nullable=False)
    confidence:      Mapped[Optional[float]]   = mapped_column(Float)
    chunk_id:        Mapped[Optional[str]]     = mapped_column(String(255))  # → Milvus meeting_transcript_chunks

    transcript: Mapped["Transcript"] = relationship(back_populates="segments")


class MeetingSummary(Base):
    __tablename__ = "meeting_summaries"
    __table_args__ = (
        CheckConstraint("summary_type IN ('brief','detailed','bullet')", name="chk_summary_type"),
    )

    summary_id:     Mapped[uuid.UUID]   = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    meeting_id:     Mapped[uuid.UUID]   = mapped_column(UUID(as_uuid=True), ForeignKey("meetings.meeting_id", ondelete="CASCADE"), nullable=False)
    summary_type:   Mapped[str]         = mapped_column(String(50), nullable=False)
    content:        Mapped[str]         = mapped_column(Text, nullable=False)
    key_topics:     Mapped[List[str]]   = mapped_column(ARRAY(String), nullable=False, default=list)
    decisions_made: Mapped[List[str]]   = mapped_column(ARRAY(String), nullable=False, default=list)
    open_questions: Mapped[List[str]]   = mapped_column(ARRAY(String), nullable=False, default=list)
    model_name:     Mapped[str]         = mapped_column(String(100), nullable=False)
    generated_at:   Mapped[datetime]    = mapped_column(DateTime(timezone=True), server_default=func.now())

    meeting: Mapped["Meeting"] = relationship(back_populates="summaries")


class ActionItem(Base):
    __tablename__ = "action_items"
    __table_args__ = (
        CheckConstraint("priority IN ('low','medium','high','critical')", name="chk_action_priority"),
        CheckConstraint("status IN ('open','in_progress','completed','cancelled')", name="chk_action_status"),
    )

    action_id:     Mapped[uuid.UUID]         = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    meeting_id:    Mapped[uuid.UUID]         = mapped_column(UUID(as_uuid=True), ForeignKey("meetings.meeting_id", ondelete="CASCADE"), nullable=False)
    title:         Mapped[str]               = mapped_column(Text, nullable=False)
    description:   Mapped[Optional[str]]     = mapped_column(Text)
    assigned_to:   Mapped[Optional[uuid.UUID]] = mapped_column(UUID(as_uuid=True), ForeignKey("users.user_id", ondelete="SET NULL"))
    assigned_name: Mapped[Optional[str]]     = mapped_column(Text)
    due_date:      Mapped[Optional[datetime]] = mapped_column(Date)
    priority:      Mapped[str]               = mapped_column(String(20), nullable=False, default="medium")
    status:        Mapped[str]               = mapped_column(String(50), nullable=False, default="open")
    source_quote:  Mapped[Optional[str]]     = mapped_column(Text)
    created_by_ai: Mapped[bool]              = mapped_column(Boolean, nullable=False, default=True)
    created_at:    Mapped[datetime]          = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at:    Mapped[datetime]          = mapped_column(DateTime(timezone=True), server_default=func.now())

    meeting: Mapped["Meeting"] = relationship(back_populates="action_items")
