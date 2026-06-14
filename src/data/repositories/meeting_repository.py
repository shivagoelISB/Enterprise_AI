"""Meeting repository — CRUD for all meeting intelligence tables."""

import uuid
import logging
from datetime import datetime, timezone
from typing import List, Optional

from sqlalchemy.orm import Session

from src.data.relational.models import (
    ActionItem,
    Meeting,
    MeetingParticipant,
    MeetingSummary,
    Transcript,
    TranscriptSegment,
)

logger = logging.getLogger(__name__)


# ---------------------------------------------------------------------------
# Meetings
# ---------------------------------------------------------------------------

def create_meeting(
    db: Session,
    *,
    title: str,
    minio_key: str,
    file_size_bytes: Optional[int] = None,
    platform: Optional[str] = None,
    language: str = "en",
) -> Meeting:
    meeting = Meeting(
        meeting_id=uuid.uuid4(),
        title=title,
        minio_key=minio_key,
        file_size_bytes=file_size_bytes,
        platform=platform,
        language=language,
        status="pending",
    )
    db.add(meeting)
    db.commit()
    db.refresh(meeting)
    logger.info("Created meeting %s: %s", meeting.meeting_id, title)
    return meeting


def get_meeting(db: Session, meeting_id: uuid.UUID) -> Optional[Meeting]:
    return db.query(Meeting).filter_by(meeting_id=meeting_id).first()


def list_meetings(db: Session, limit: int = 50, offset: int = 0) -> List[Meeting]:
    return (
        db.query(Meeting)
        .order_by(Meeting.created_at.desc())
        .offset(offset)
        .limit(limit)
        .all()
    )


def list_accessible_meetings(
    db: Session,
    user_id: uuid.UUID,
    is_superuser: bool,
    limit: int = 50,
    offset: int = 0,
) -> tuple[List[Meeting], int]:
    """Return meetings the user can access and the total count.

    Access is granted when the user is a participant in the meeting or is a superuser.
    """
    if is_superuser:
        q = db.query(Meeting)
    else:
        q = (
            db.query(Meeting)
            .join(MeetingParticipant, MeetingParticipant.meeting_id == Meeting.meeting_id)
            .filter(MeetingParticipant.user_id == user_id)
            .distinct()
        )
    total = q.count()
    meetings = q.order_by(Meeting.created_at.desc()).offset(offset).limit(limit).all()
    return meetings, total


def user_can_access_meeting(db: Session, user_id: uuid.UUID, meeting_id: uuid.UUID, is_superuser: bool) -> bool:
    """Return True if the user is a participant in the meeting or is a superuser."""
    if is_superuser:
        return True
    return (
        db.query(MeetingParticipant)
        .filter_by(meeting_id=meeting_id, user_id=user_id)
        .first()
    ) is not None


def get_accessible_meeting_ids(db: Session, user_id: uuid.UUID, is_superuser: bool) -> set[str]:
    """Return the set of meeting_id strings the user may access.

    Superusers/executives get all meetings; others get only meetings where they are a participant.
    Returns None is intentionally avoided — callers always get a set (possibly all meetings).
    """
    if is_superuser:
        rows = db.query(Meeting.meeting_id).all()
    else:
        rows = (
            db.query(MeetingParticipant.meeting_id)
            .filter(MeetingParticipant.user_id == user_id)
            .distinct()
            .all()
        )
    return {str(r[0]) for r in rows}


def set_meeting_status(db: Session, meeting: Meeting, status: str) -> Meeting:
    meeting.status = status
    if status == "processing" and meeting.actual_start is None:
        meeting.actual_start = datetime.now(timezone.utc)
    elif status in ("completed", "failed"):
        meeting.actual_end = datetime.now(timezone.utc)
        if meeting.actual_start:
            delta = meeting.actual_end - meeting.actual_start
            meeting.duration_seconds = int(delta.total_seconds())
    db.commit()
    return meeting


# ---------------------------------------------------------------------------
# Transcripts
# ---------------------------------------------------------------------------

def create_transcript(
    db: Session,
    *,
    meeting_id: uuid.UUID,
    full_text: str,
    word_count: int,
    transcription_model: str,
    language: str = "en",
    confidence_avg: Optional[float] = None,
) -> Transcript:
    transcript = Transcript(
        transcript_id=uuid.uuid4(),
        meeting_id=meeting_id,
        full_text=full_text,
        word_count=word_count,
        transcription_model=transcription_model,
        language=language,
        confidence_avg=confidence_avg,
    )
    db.add(transcript)
    db.commit()
    db.refresh(transcript)
    return transcript


def get_transcript_by_meeting(db: Session, meeting_id: uuid.UUID) -> Optional[Transcript]:
    return db.query(Transcript).filter_by(meeting_id=meeting_id).first()


# ---------------------------------------------------------------------------
# Transcript segments
# ---------------------------------------------------------------------------

def bulk_create_segments(
    db: Session,
    *,
    transcript_id: uuid.UUID,
    meeting_id: uuid.UUID,
    segments: List[dict],
) -> List[TranscriptSegment]:
    """Insert all segments for a transcript in one commit.

    Each dict in `segments` must have:
        speaker_label, start_time_ms, end_time_ms, text
    Optional: confidence, chunk_id
    """
    rows = [
        TranscriptSegment(
            segment_id=uuid.uuid4(),
            transcript_id=transcript_id,
            meeting_id=meeting_id,
            speaker_label=seg["speaker_label"],
            start_time_ms=seg["start_time_ms"],
            end_time_ms=seg["end_time_ms"],
            text=seg["text"],
            confidence=seg.get("confidence"),
            chunk_id=seg.get("chunk_id"),
        )
        for seg in segments
    ]
    db.bulk_save_objects(rows)
    db.commit()
    return rows


def get_segments_by_meeting(db: Session, meeting_id: uuid.UUID) -> List[TranscriptSegment]:
    return (
        db.query(TranscriptSegment)
        .filter_by(meeting_id=meeting_id)
        .order_by(TranscriptSegment.start_time_ms)
        .all()
    )


# ---------------------------------------------------------------------------
# Summaries
# ---------------------------------------------------------------------------

def create_summary(
    db: Session,
    *,
    meeting_id: uuid.UUID,
    summary_type: str,
    content: str,
    key_topics: List[str],
    decisions_made: List[str],
    open_questions: List[str],
    model_name: str,
) -> MeetingSummary:
    summary = MeetingSummary(
        summary_id=uuid.uuid4(),
        meeting_id=meeting_id,
        summary_type=summary_type,
        content=content,
        key_topics=key_topics,
        decisions_made=decisions_made,
        open_questions=open_questions,
        model_name=model_name,
    )
    db.add(summary)
    db.commit()
    db.refresh(summary)
    return summary


def get_summaries_by_meeting(db: Session, meeting_id: uuid.UUID) -> List[MeetingSummary]:
    return db.query(MeetingSummary).filter_by(meeting_id=meeting_id).all()


# ---------------------------------------------------------------------------
# Action items
# ---------------------------------------------------------------------------

def bulk_create_action_items(
    db: Session,
    *,
    meeting_id: uuid.UUID,
    items: List[dict],
) -> List[ActionItem]:
    """Insert action items extracted by the LLM.

    Each dict may have: title, description, assigned_name, due_date,
                        priority, source_quote
    """
    rows = [
        ActionItem(
            action_id=uuid.uuid4(),
            meeting_id=meeting_id,
            title=item["title"],
            description=item.get("description"),
            assigned_name=item.get("assigned_name") or item.get("assigned_to"),
            due_date=item.get("due_date"),
            priority=item.get("priority", "medium"),
            source_quote=item.get("source_quote"),
            created_by_ai=True,
        )
        for item in items
    ]
    db.bulk_save_objects(rows)
    db.commit()
    return rows


def get_action_items_by_meeting(db: Session, meeting_id: uuid.UUID) -> List[ActionItem]:
    return (
        db.query(ActionItem)
        .filter_by(meeting_id=meeting_id)
        .order_by(ActionItem.created_at)
        .all()
    )
