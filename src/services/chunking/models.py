"""Core data models for the chunking framework.

All chunkers consume Document and produce List[Chunk].
StructureMetadata captures document-type-specific layout information
so that chunkers can make content-aware splitting decisions.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass, field
from enum import Enum
from typing import Any, Optional


# ── enums ────────────────────────────────────────────────────────────

class SourceType(str, Enum):
    PDF = "pdf"
    DOCX = "docx"
    XLSX = "xlsx"
    PPTX = "pptx"
    TXT = "txt"
    EMAIL = "email"
    TRANSCRIPT = "transcript"
    HTML = "html"


class DocType(str, Enum):
    POLICY = "policy"
    CONTRACT = "contract"
    REPORT = "report"
    MEMO = "memo"
    INTERNAL_COMMUNICATION = "internal_communication"
    TRANSCRIPT = "transcript"
    SPREADSHEET = "spreadsheet"
    SLIDES = "slides"


class ChunkType(str, Enum):
    HEADING = "heading"
    CLAUSE = "clause"
    PARAGRAPH = "paragraph"
    TABLE = "table"
    SLIDE = "slide"
    SPEAKER_TURN = "speaker_turn"
    FALLBACK = "fallback"


# ── structure metadata ───────────────────────────────────────────────

@dataclass
class HeadingNode:
    """A detected heading / section title."""
    level: int
    text: str
    start_offset: int
    end_offset: int


@dataclass
class ClauseNode:
    """A legal clause or numbered paragraph."""
    clause_id: str          # e.g. "3.2.1"
    text: str
    start_offset: int
    end_offset: int
    parent_clause_id: Optional[str] = None


@dataclass
class TableBlock:
    """A contiguous table region inside a document or spreadsheet."""
    sheet_name: Optional[str] = None
    headers: list[str] = field(default_factory=list)
    rows: list[list[str]] = field(default_factory=list)
    start_row: int = 0
    end_row: int = 0


@dataclass
class SlideBlock:
    """One slide from a PPTX deck."""
    slide_no: int
    title: str = ""
    body: str = ""
    notes: str = ""


@dataclass
class SpeakerTurn:
    """One contiguous segment by a single speaker."""
    speaker: str
    text: str
    start_time_ms: Optional[int] = None
    end_time_ms: Optional[int] = None


@dataclass
class StructureMetadata:
    """Aggregated structural features extracted from a document.

    Chunkers inspect whichever fields are populated and ignore the rest.
    """
    headings: list[HeadingNode] = field(default_factory=list)
    clauses: list[ClauseNode] = field(default_factory=list)
    tables: list[TableBlock] = field(default_factory=list)
    slides: list[SlideBlock] = field(default_factory=list)
    speaker_turns: list[SpeakerTurn] = field(default_factory=list)
    pages: list[tuple[int, int]] = field(default_factory=list)  # (start_offset, end_offset)


# ── document ─────────────────────────────────────────────────────────

@dataclass
class Document:
    """A single ingested document ready for chunking."""
    doc_id: str
    source_type: SourceType
    doc_type: DocType
    title: str
    language: str                       # ISO 639-1: "ar", "en", "mixed"
    text: str
    structure: StructureMetadata = field(default_factory=StructureMetadata)
    metadata: dict[str, Any] = field(default_factory=dict)


# ── chunk ────────────────────────────────────────────────────────────

@dataclass
class Chunk:
    """An individual chunk produced by a chunking strategy.

    Carries enough metadata for downstream retrieval, citation,
    and governance traceability.
    """
    chunk_id: str
    doc_id: str
    chunk_type: ChunkType
    text: str
    token_count: int
    language: str

    # positional traceability
    start_offset: int = 0
    end_offset: int = 0

    # optional contextual metadata
    page_no: Optional[int] = None
    section_title: Optional[str] = None
    clause_id: Optional[str] = None
    sheet_name: Optional[str] = None
    slide_no: Optional[int] = None
    speaker: Optional[str] = None
    start_time_ms: Optional[int] = None
    end_time_ms: Optional[int] = None
    entities: list[str] = field(default_factory=list)
    compliance_tags: list[str] = field(default_factory=list)
    parent_chunk_id: Optional[str] = None

    # Arabic traceability — original text before normalisation
    original_text: Optional[str] = None

    @staticmethod
    def make_id(doc_id: str, index: int) -> str:
        return f"{doc_id}::c{index:04d}"
