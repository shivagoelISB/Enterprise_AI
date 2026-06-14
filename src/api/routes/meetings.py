"""Meeting Intelligence routes.

POST /api/meetings/upload          Upload a recording and queue processing
GET  /api/meetings/                List all meetings
GET  /api/meetings/{meeting_id}    Get meeting detail
GET  /api/meetings/{meeting_id}/transcript   Full transcript + segments
GET  /api/meetings/{meeting_id}/summary      AI-generated summaries
GET  /api/meetings/{meeting_id}/action-items Extracted action items
"""

import logging
import os
import uuid
from typing import Any
from pathlib import Path

from fastapi import APIRouter, Depends, HTTPException, UploadFile, File, Form, Query
from sqlalchemy import bindparam, text
from sqlalchemy.orm import Session

# Maximum upload size: 500 MB
_MAX_FILE_BYTES = int(os.getenv("MEETING_MAX_UPLOAD_BYTES", str(500 * 1024 * 1024)))

# Magic-byte signatures for allowed audio/video containers.
# Each entry: (extension set, byte offset, expected prefix bytes)
_MAGIC_SIGNATURES: list[tuple[set[str], int, bytes]] = [
    ({".mp4", ".m4a", ".mov"},  4,  b"ftyp"),          # ISO base media
    ({".mkv"},                  0,  b"\x1a\x45\xdf\xa3"),  # EBML / Matroska
    ({".webm"},                 0,  b"\x1a\x45\xdf\xa3"),  # WebM shares EBML header
    ({".mp3"},                  0,  b"\xff\xfb"),        # MP3 MPEG sync (most common)
    ({".mp3"},                  0,  b"\xff\xf3"),        # MP3 MPEG sync (alt)
    ({".mp3"},                  0,  b"\xff\xf2"),        # MP3 MPEG sync (alt)
    ({".mp3"},                  0,  b"ID3"),             # MP3 with ID3 tag
    ({".wav"},                  0,  b"RIFF"),            # WAV / RIFF container
]

from src.api.schemas.meetings import (
    ActionItemListResponse,
    ActionItemSchema,
    MeetingListResponse,
    MeetingSchema,
    MeetingUploadResponse,
    MeetingSummarySchema,
    SummaryListResponse,
    TranscriptResponse,
    TranscriptSegmentSchema,
)
from src.api.middleware.auth import get_current_user, require_user
from src.data.relational.database import get_db
from src.data.repositories import meeting_repository as repo

logger = logging.getLogger(__name__)
router = APIRouter(prefix="/api/meetings", tags=["Meeting Intelligence"])

MINIO_ENDPOINT   = os.getenv("MINIO_ENDPOINT",   "localhost:9000")
MINIO_ACCESS_KEY = os.getenv("MINIO_ROOT_USER",     "admin")
MINIO_SECRET_KEY = os.getenv("MINIO_ROOT_PASSWORD", "devpassword123")
MINIO_SECURE     = os.getenv("MINIO_SECURE", "false").lower() == "true"
MINIO_BUCKET     = os.getenv("MINIO_BUCKET_MEETINGS", "enterprise-ai-meetings")

SAMPLE_MEETING_SPEAKER_ALIASES: dict[str, tuple[str, ...]] = {
    "nikhil": ("Nikhil Rao", "نيخيل راو"),
    "fatima": ("Fatima Al Nouri", "فاطمة النوري"),
}


def _minio_client():
    from minio import Minio  # type: ignore
    return Minio(
        MINIO_ENDPOINT,
        access_key=MINIO_ACCESS_KEY,
        secret_key=MINIO_SECRET_KEY,
        secure=MINIO_SECURE,
    )


def _validate_magic_bytes(data: bytes, suffix: str) -> bool:
    """Return True if the file's magic bytes match at least one known signature for the given extension."""
    for ext_set, offset, magic in _MAGIC_SIGNATURES:
        if suffix in ext_set:
            chunk = data[offset: offset + len(magic)]
            if chunk == magic:
                return True
    # WAV check: RIFF....WAVE
    if suffix == ".wav" and len(data) >= 12 and data[:4] == b"RIFF" and data[8:12] == b"WAVE":
        return True
    return False


# ---------------------------------------------------------------------------
# Upload
# ---------------------------------------------------------------------------

@router.post("/upload", response_model=MeetingUploadResponse, status_code=202)
async def upload_meeting(
    file: UploadFile = File(...),
    title: str = Form(..., min_length=1, max_length=256),
    platform: str = Form(default="other", max_length=64),
    language: str = Form(default="en", max_length=8),
    db: Session = Depends(get_db),
) -> MeetingUploadResponse:
    """Upload a meeting recording and queue it for processing.

    Supported formats: MP4, MKV, MOV, MP3, WAV, M4A, WEBM.
    The recording is stored in MinIO and a Celery task processes it asynchronously.
    """
    # Extension whitelist
    suffix = Path(file.filename or "recording.mp4").suffix.lower()
    allowed = {".mp4", ".mkv", ".mov", ".mp3", ".wav", ".m4a", ".webm"}
    if suffix not in allowed:
        raise HTTPException(status_code=400, detail=f"Unsupported format '{suffix}'. Allowed: {sorted(allowed)}")

    # Read into memory — enforcing size limit via chunked read
    content = await file.read(_MAX_FILE_BYTES + 1)
    if len(content) > _MAX_FILE_BYTES:
        raise HTTPException(
            status_code=413,
            detail=f"File too large. Maximum allowed size is {_MAX_FILE_BYTES // (1024 * 1024)} MB.",
        )
    file_size = len(content)

    # Magic-byte validation: reject files whose content doesn't match declared extension
    if not _validate_magic_bytes(content, suffix):
        raise HTTPException(
            status_code=400,
            detail=(
                f"File content does not match the declared extension '{suffix}'. "
                "Ensure you are uploading a valid audio/video file."
            ),
        )

    # Upload to MinIO
    minio_key = f"meetings/{uuid.uuid4()}{suffix}"

    try:
        import io
        client = _minio_client()
        # Ensure bucket exists
        if not client.bucket_exists(MINIO_BUCKET):
            client.make_bucket(MINIO_BUCKET)
        client.put_object(MINIO_BUCKET, minio_key, io.BytesIO(content), length=file_size)
        logger.info("Uploaded meeting recording: %s (%d bytes)", minio_key, file_size)
    except Exception as exc:
        logger.error("MinIO upload failed: %s", exc)
        raise HTTPException(status_code=500, detail=f"Storage error: {exc}")

    # Register meeting row
    meeting = repo.create_meeting(
        db,
        title=title,
        minio_key=minio_key,
        file_size_bytes=file_size,
        platform=platform,
        language=language.strip(),
    )

    # Queue Celery task
    try:
        from src.workers.meeting_pipeline import process_meeting_task
        task = process_meeting_task.apply_async(
            kwargs={
                "meeting_id": str(meeting.meeting_id),
                "minio_key": minio_key,
            },
            queue="meeting"
        )
        task_id = task.id
    except Exception as exc:
        logger.warning("Failed to queue meeting task: %s", exc)
        task_id = "unavailable"

    return MeetingUploadResponse(
        meeting_id=str(meeting.meeting_id),
        task_id=task_id,
        status="queued",
        message=f"Meeting '{title}' uploaded and queued for processing.",
    )


# ---------------------------------------------------------------------------
# List meetings
# ---------------------------------------------------------------------------

@router.get("/", response_model=MeetingListResponse)
def list_meetings(
    limit: int = 20,
    offset: int = 0,
    db: Session = Depends(get_db),
    current_user: dict = Depends(require_user),
) -> MeetingListResponse:
    user_id = uuid.UUID(current_user["sub"])
    is_superuser = current_user.get("role") == "executive"
    meetings, total = repo.list_accessible_meetings(
        db, user_id=user_id, is_superuser=is_superuser, limit=limit, offset=offset
    )
    return MeetingListResponse(
        meetings=[
            MeetingSchema(
                meeting_id=str(m.meeting_id),
                title=m.title,
                platform=m.platform,
                status=m.status,
                language=m.language,
                duration_seconds=m.duration_seconds,
                scheduled_start=m.scheduled_start,
                actual_start=m.actual_start,
                actual_end=m.actual_end,
                created_at=m.created_at,
            )
            for m in meetings
        ],
        total=total,
    )


# ---------------------------------------------------------------------------
# Synthetic evaluation samples
# ---------------------------------------------------------------------------

def _sample_meeting_speaker_aliases(current_user: dict) -> list[str]:
    username = str(current_user.get("username") or "").strip().lower()
    return [alias.lower() for alias in SAMPLE_MEETING_SPEAKER_ALIASES.get(username, ())]


@router.get("/evaluation-samples")
def list_evaluation_meeting_samples(
    limit: int = Query(250, ge=1, le=1000),
    db: Session = Depends(get_db),
    current_user: dict = Depends(require_user),
) -> dict[str, list[dict[str, Any]]]:
    """List synthetic meeting fixtures used by Meeting Intelligence evaluation."""
    is_executive = current_user.get("role") == "executive"
    speaker_aliases = [] if is_executive else _sample_meeting_speaker_aliases(current_user)

    if not is_executive and not speaker_aliases:
        raise HTTPException(status_code=403, detail="Access denied: executive role or meeting speaker required")

    sample_filter = ""
    params: dict[str, Any] = {"limit": limit}
    if not is_executive:
        sample_filter = """
            AND EXISTS (
                SELECT 1
                FROM jsonb_array_elements(speakers) AS speaker
                WHERE lower(trim(COALESCE(
                    speaker->>'display_name',
                    speaker->>'name',
                    speaker->>'speaker_name'
                ))) IN :speaker_aliases
            )
        """
        params["speaker_aliases"] = speaker_aliases

    stmt = text(
        f"""
            SELECT
                id,
                run_id,
                minio_bucket,
                minio_key,
                file_name,
                meeting_title,
                meeting_type,
                language,
                duration_minutes,
                speaker_count,
                speakers,
                transcript_segments,
                full_transcript,
                gold_summary,
                gold_decisions,
                gold_action_items,
                gold_open_questions,
                noise_level,
                noise_profile,
                model_name,
                prompt_version,
                file_size_bytes,
                created_at,
                uploaded_at
            FROM sample_meetings_for_evaluation
            WHERE is_active = true
            {sample_filter}
            ORDER BY created_at DESC
            LIMIT :limit
            """
    )
    if not is_executive:
        stmt = stmt.bindparams(bindparam("speaker_aliases", expanding=True))

    rows = db.execute(stmt, params).mappings()
    return {"meetings": [dict(row) for row in rows]}


# ---------------------------------------------------------------------------
# Meeting detail
# ---------------------------------------------------------------------------

def _get_meeting_or_404(db: Session, meeting_id: str):
    try:
        mid = uuid.UUID(meeting_id)
    except ValueError:
        raise HTTPException(status_code=400, detail="Invalid meeting_id format")
    meeting = repo.get_meeting(db, mid)
    if not meeting:
        raise HTTPException(status_code=404, detail=f"Meeting {meeting_id} not found")
    return meeting


def _check_meeting_access(db: Session, current_user: dict, meeting_id: uuid.UUID) -> None:
    """Raise 403 if the user is neither a meeting participant nor an executive/superuser."""
    is_superuser = current_user.get("role") == "executive"
    user_id = uuid.UUID(current_user["sub"])
    if not repo.user_can_access_meeting(db, user_id, meeting_id, is_superuser):
        raise HTTPException(status_code=403, detail="Access denied: you are not a participant in this meeting")


@router.get("/{meeting_id}", response_model=MeetingSchema)
def get_meeting(
    meeting_id: str,
    db: Session = Depends(get_db),
    current_user: dict = Depends(require_user),
) -> MeetingSchema:
    m = _get_meeting_or_404(db, meeting_id)
    _check_meeting_access(db, current_user, m.meeting_id)
    return MeetingSchema(
        meeting_id=str(m.meeting_id),
        title=m.title,
        platform=m.platform,
        status=m.status,
        language=m.language,
        duration_seconds=m.duration_seconds,
        scheduled_start=m.scheduled_start,
        actual_start=m.actual_start,
        actual_end=m.actual_end,
        created_at=m.created_at,
    )


# ---------------------------------------------------------------------------
# Transcript
# ---------------------------------------------------------------------------

@router.get("/{meeting_id}/transcript", response_model=TranscriptResponse)
def get_transcript(
    meeting_id: str,
    db: Session = Depends(get_db),
    current_user: dict = Depends(require_user),
) -> TranscriptResponse:
    meeting = _get_meeting_or_404(db, meeting_id)
    _check_meeting_access(db, current_user, meeting.meeting_id)
    transcript = repo.get_transcript_by_meeting(db, meeting.meeting_id)
    if not transcript:
        raise HTTPException(status_code=404, detail="Transcript not yet available")

    segments = repo.get_segments_by_meeting(db, meeting.meeting_id)
    return TranscriptResponse(
        meeting_id=meeting_id,
        transcript_id=str(transcript.transcript_id),
        full_text=transcript.full_text,
        word_count=transcript.word_count,
        language=transcript.language,
        transcription_model=transcript.transcription_model,
        confidence_avg=transcript.confidence_avg,
        segments=[
            TranscriptSegmentSchema(
                segment_id=str(s.segment_id),
                speaker_label=s.speaker_label,
                start_time_ms=s.start_time_ms,
                end_time_ms=s.end_time_ms,
                text=s.text,
                confidence=s.confidence,
            )
            for s in segments
        ],
    )


# ---------------------------------------------------------------------------
# Summary
# ---------------------------------------------------------------------------

@router.get("/{meeting_id}/summary", response_model=SummaryListResponse)
def get_summary(
    meeting_id: str,
    db: Session = Depends(get_db),
    current_user: dict = Depends(require_user),
) -> SummaryListResponse:
    meeting = _get_meeting_or_404(db, meeting_id)
    _check_meeting_access(db, current_user, meeting.meeting_id)
    summaries = repo.get_summaries_by_meeting(db, meeting.meeting_id)
    if not summaries:
        raise HTTPException(status_code=404, detail="Summary not yet available")
    return SummaryListResponse(
        meeting_id=meeting_id,
        summaries=[
            MeetingSummarySchema(
                summary_id=str(s.summary_id),
                summary_type=s.summary_type,
                content=s.content,
                key_topics=s.key_topics,
                decisions_made=s.decisions_made,
                open_questions=s.open_questions,
                model_name=s.model_name,
                generated_at=s.generated_at,
            )
            for s in summaries
        ],
    )


# ---------------------------------------------------------------------------
# Action items
# ---------------------------------------------------------------------------

@router.get("/{meeting_id}/action-items", response_model=ActionItemListResponse)
def get_action_items(
    meeting_id: str,
    db: Session = Depends(get_db),
    current_user: dict = Depends(require_user),
) -> ActionItemListResponse:
    meeting = _get_meeting_or_404(db, meeting_id)
    _check_meeting_access(db, current_user, meeting.meeting_id)
    items = repo.get_action_items_by_meeting(db, meeting.meeting_id)
    return ActionItemListResponse(
        meeting_id=meeting_id,
        action_items=[
            ActionItemSchema(
                action_id=str(i.action_id),
                title=i.title,
                description=i.description,
                assigned_name=i.assigned_name,
                due_date=i.due_date,
                priority=i.priority,
                status=i.status,
                source_quote=i.source_quote,
                created_by_ai=i.created_by_ai,
                created_at=i.created_at,
            )
            for i in items
        ],
    )
