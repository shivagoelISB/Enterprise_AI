"""Pydantic request/response models for Meeting Intelligence endpoints."""

import re
from datetime import date, datetime
from typing import List, Literal, Optional

from pydantic import BaseModel, Field, field_validator

_SAFE_TEXT_RE = re.compile(r"^[\w\s\-\.,'\"()\[\]]+$")
_LANG_CODES = {"en", "ar", "fr", "es", "de", "zh", "hi", "tr", "ur"}


# ---------------------------------------------------------------------------
# Upload
# ---------------------------------------------------------------------------

class MeetingUploadResponse(BaseModel):
    meeting_id: str
    task_id: str
    status: str
    message: str


# ---------------------------------------------------------------------------
# Meeting listing / detail
# ---------------------------------------------------------------------------

class MeetingSchema(BaseModel):
    meeting_id: str
    title: str = Field(..., min_length=1, max_length=256)
    platform: Optional[str] = Field(default=None, max_length=64)
    status: str
    language: str = Field(..., max_length=8)
    duration_seconds: Optional[int] = Field(default=None, ge=0)
    scheduled_start: Optional[datetime]
    actual_start: Optional[datetime]
    actual_end: Optional[datetime]
    created_at: datetime


class MeetingListResponse(BaseModel):
    meetings: List[MeetingSchema]
    total: int


# ---------------------------------------------------------------------------
# Transcript
# ---------------------------------------------------------------------------

class TranscriptSegmentSchema(BaseModel):
    segment_id: str
    speaker_label: str
    start_time_ms: int
    end_time_ms: int
    text: str
    confidence: Optional[float]


class TranscriptResponse(BaseModel):
    meeting_id: str
    transcript_id: str
    full_text: str
    word_count: Optional[int]
    language: str
    transcription_model: str
    confidence_avg: Optional[float]
    segments: List[TranscriptSegmentSchema]


# ---------------------------------------------------------------------------
# Summary
# ---------------------------------------------------------------------------

class MeetingSummarySchema(BaseModel):
    summary_id: str
    summary_type: str
    content: str
    key_topics: List[str]
    decisions_made: List[str]
    open_questions: List[str]
    model_name: str
    generated_at: datetime


class SummaryListResponse(BaseModel):
    meeting_id: str
    summaries: List[MeetingSummarySchema]


# ---------------------------------------------------------------------------
# Action items
# ---------------------------------------------------------------------------

class ActionItemSchema(BaseModel):
    action_id: str
    title: str
    description: Optional[str]
    assigned_name: Optional[str]
    due_date: Optional[date]
    priority: str
    status: str
    source_quote: Optional[str]
    created_by_ai: bool
    created_at: datetime


class ActionItemListResponse(BaseModel):
    meeting_id: str
    action_items: List[ActionItemSchema]
