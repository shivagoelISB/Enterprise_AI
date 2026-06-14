"""Unit tests for the chunking framework."""

from __future__ import annotations

import pytest

from src.services.chunking.base import ChunkingConfig
from src.services.chunking.fallback import FallbackTokenChunker
from src.services.chunking.legal import LegalChunker
from src.services.chunking.meeting import MeetingChunker
from src.services.chunking.models import (
    Chunk,
    ChunkType,
    ClauseNode,
    DocType,
    Document,
    HeadingNode,
    SlideBlock,
    SourceType,
    SpeakerTurn,
    StructureMetadata,
    TableBlock,
)
from src.services.chunking.orchestrator import ChunkingOrchestrator
from src.services.chunking.report import ReportChunker
from src.services.chunking.slides import SlideChunker
from src.services.chunking.spreadsheet import SpreadsheetChunker
from src.services.chunking.utils import (
    count_tokens,
    detect_language,
    normalize_arabic,
    split_sentences,
)
from src.services.chunking.validation import run_default_checks


# ═══════════════════════════════════════════════════════════════════════
# Utility tests
# ═══════════════════════════════════════════════════════════════════════

class TestUtils:
    def test_count_tokens_nonempty(self):
        assert count_tokens("Hello world this is a test") > 0

    def test_count_tokens_empty(self):
        assert count_tokens("") == 0

    def test_detect_language_english(self):
        assert detect_language("This is an English sentence.") == "en"

    def test_detect_language_arabic(self):
        assert detect_language("\u0647\u0630\u0627 \u0646\u0635 \u0639\u0631\u0628\u064A \u0628\u0633\u064A\u0637") == "ar"

    def test_detect_language_mixed(self):
        assert detect_language("Hello \u0645\u0631\u062D\u0628\u0627 world \u0639\u0627\u0644\u0645") == "mixed"

    def test_detect_language_empty(self):
        assert detect_language("") == "en"

    def test_normalize_arabic_strips_tashkeel(self):
        with_diacritics = "\u0643\u064E\u062A\u064E\u0628\u064E"  # كَتَبَ
        normalized = normalize_arabic(with_diacritics)
        assert "\u064E" not in normalized  # fatha removed

    def test_normalize_arabic_alef_variants(self):
        assert normalize_arabic("\u0623\u062D\u0645\u062F") == normalize_arabic("\u0627\u062D\u0645\u062F")

    def test_normalize_arabic_tatweel(self):
        assert normalize_arabic("\u0639\u0640\u0640\u0631\u0628\u064A") == normalize_arabic("\u0639\u0631\u0628\u064A")

    def test_split_sentences_english(self):
        text = "First sentence. Second sentence! Third one?"
        sents = split_sentences(text)
        assert len(sents) >= 2

    def test_split_sentences_arabic(self):
        text = "\u0627\u0644\u062C\u0645\u0644\u0629 \u0627\u0644\u0623\u0648\u0644\u0649. \u0627\u0644\u062C\u0645\u0644\u0629 \u0627\u0644\u062B\u0627\u0646\u064A\u0629."
        sents = split_sentences(text)
        assert len(sents) >= 2


# ═══════════════════════════════════════════════════════════════════════
# Chunker tests
# ═══════════════════════════════════════════════════════════════════════

def _make_doc(text: str, doc_type: DocType = DocType.REPORT, **kwargs) -> Document:
    return Document(
        doc_id="test-doc-001",
        source_type=SourceType.PDF,
        doc_type=doc_type,
        title="Test Document",
        language="en",
        text=text,
        **kwargs,
    )


class TestFallbackChunker:
    def test_short_text_single_chunk(self):
        doc = _make_doc("A short piece of text.")
        chunks = FallbackTokenChunker().chunk(doc)
        assert len(chunks) == 1
        assert chunks[0].chunk_type == ChunkType.FALLBACK

    def test_long_text_multiple_chunks(self):
        doc = _make_doc("word " * 2000)
        config = ChunkingConfig(max_tokens=200)
        chunks = FallbackTokenChunker(config).chunk(doc)
        assert len(chunks) > 1

    def test_chunk_ids_unique(self):
        doc = _make_doc("word " * 2000)
        config = ChunkingConfig(max_tokens=200)
        chunks = FallbackTokenChunker(config).chunk(doc)
        ids = [c.chunk_id for c in chunks]
        assert len(ids) == len(set(ids))

    def test_all_chunks_have_doc_id(self):
        doc = _make_doc("word " * 500)
        chunks = FallbackTokenChunker().chunk(doc)
        assert all(c.doc_id == "test-doc-001" for c in chunks)


class TestLegalChunker:
    def test_clause_detection(self):
        text = (
            "1. Definitions. Terms used herein.\n"
            "2. Scope. This policy applies to all.\n"
            "3. Obligations. All parties must comply.\n"
        )
        doc = _make_doc(text, DocType.POLICY)
        chunks = LegalChunker().chunk(doc)
        assert len(chunks) >= 2
        assert any(c.clause_id for c in chunks)

    def test_structured_clauses(self):
        clauses = [
            ClauseNode("1", "Clause one text here.", 0, 20),
            ClauseNode("2", "Clause two text here.", 21, 42),
        ]
        doc = _make_doc(
            "Clause one text here.\nClause two text here.",
            DocType.POLICY,
            structure=StructureMetadata(clauses=clauses),
        )
        chunks = LegalChunker().chunk(doc)
        assert len(chunks) >= 1
        assert any(c.clause_id == "1" for c in chunks)

    def test_fallback_when_no_structure(self):
        doc = _make_doc("Just a paragraph of plain text with no clauses or headings.", DocType.POLICY)
        chunks = LegalChunker().chunk(doc)
        assert len(chunks) >= 1

    def test_arabic_legal_headings(self):
        text = (
            "\u0627\u0644\u0645\u0627\u062F\u0629 1 - \u0627\u0644\u062A\u0639\u0631\u064A\u0641\u0627\u062A\n"
            "\u064A\u0642\u0635\u062F \u0628\u0627\u0644\u0645\u0635\u0637\u0644\u062D\u0627\u062A \u0627\u0644\u062A\u0627\u0644\u064A\u0629.\n\n"
            "\u0627\u0644\u0645\u0627\u062F\u0629 2 - \u0646\u0637\u0627\u0642 \u0627\u0644\u062A\u0637\u0628\u064A\u0642\n"
            "\u064A\u0633\u0631\u064A \u0647\u0630\u0627 \u0627\u0644\u0646\u0638\u0627\u0645 \u0639\u0644\u0649 \u0627\u0644\u062C\u0645\u064A\u0639."
        )
        doc = _make_doc(text, DocType.POLICY)
        chunks = LegalChunker().chunk(doc)
        assert len(chunks) >= 2


class TestReportChunker:
    def test_heading_detection(self):
        text = (
            "EXECUTIVE SUMMARY\n\nThe company performed well this quarter.\n\n"
            "REVENUE ANALYSIS\n\nRevenue grew by 12% year-over-year."
        )
        doc = _make_doc(text)
        chunks = ReportChunker().chunk(doc)
        assert len(chunks) >= 2

    def test_paragraph_fallback(self):
        text = "First paragraph.\n\nSecond paragraph.\n\nThird paragraph."
        doc = _make_doc(text)
        chunks = ReportChunker().chunk(doc)
        assert len(chunks) >= 1

    def test_preserves_section_title(self):
        headings = [
            HeadingNode(1, "SUMMARY", 0, 7),
            HeadingNode(1, "DETAILS", 50, 57),
        ]
        text = "SUMMARY\n" + "Summary text. " * 5 + "\nDETAILS\n" + "Details text. " * 5
        doc = _make_doc(text, structure=StructureMetadata(headings=headings))
        chunks = ReportChunker().chunk(doc)
        assert any(c.section_title for c in chunks)


class TestSpreadsheetChunker:
    def test_table_chunking(self):
        table = TableBlock(
            sheet_name="Sheet1",
            headers=["Name", "Value"],
            rows=[["A", "100"], ["B", "200"], ["C", "300"]],
            start_row=0,
            end_row=3,
        )
        doc = _make_doc(
            "Name\tValue\nA\t100\nB\t200\nC\t300",
            DocType.SPREADSHEET,
            structure=StructureMetadata(tables=[table]),
        )
        doc.source_type = SourceType.XLSX
        chunks = SpreadsheetChunker().chunk(doc)
        assert len(chunks) >= 1
        assert all(c.chunk_type == ChunkType.TABLE for c in chunks)
        assert "Sheet1" in chunks[0].text

    def test_sheet_name_preserved(self):
        table = TableBlock(sheet_name="Finance_Q1", headers=["Col"], rows=[["val"]])
        doc = _make_doc("Col\nval", DocType.SPREADSHEET, structure=StructureMetadata(tables=[table]))
        chunks = SpreadsheetChunker().chunk(doc)
        assert chunks[0].sheet_name == "Finance_Q1"


class TestSlideChunker:
    def test_one_slide_per_chunk(self):
        slides = [
            SlideBlock(1, "Title", "Body one"),
            SlideBlock(2, "Title 2", "Body two"),
        ]
        doc = _make_doc(
            "Title\nBody one\n\nTitle 2\nBody two",
            DocType.SLIDES,
            structure=StructureMetadata(slides=slides),
        )
        chunks = SlideChunker().chunk(doc)
        assert len(chunks) == 2
        assert chunks[0].slide_no == 1
        assert chunks[1].slide_no == 2


class TestMeetingChunker:
    def test_speaker_turn_chunking(self):
        turns = [
            SpeakerTurn("Alice", "Hello everyone.", 0, 5000),
            SpeakerTurn("Bob", "Hi Alice, let's begin.", 5001, 10000),
            SpeakerTurn("Alice", "Today we discuss the roadmap.", 10001, 20000),
        ]
        doc = _make_doc(
            "[Alice] Hello everyone.\n[Bob] Hi Alice.\n[Alice] Today we discuss the roadmap.",
            DocType.TRANSCRIPT,
            structure=StructureMetadata(speaker_turns=turns),
        )
        doc.source_type = SourceType.TRANSCRIPT
        chunks = MeetingChunker().chunk(doc)
        assert len(chunks) >= 1
        assert all(c.speaker for c in chunks)

    def test_preserves_timestamps(self):
        turns = [SpeakerTurn("Alice", "Hello.", 0, 5000)]
        doc = _make_doc(
            "Hello.",
            DocType.TRANSCRIPT,
            structure=StructureMetadata(speaker_turns=turns),
        )
        chunks = MeetingChunker().chunk(doc)
        assert chunks[0].start_time_ms == 0
        assert chunks[0].end_time_ms == 5000


# ═══════════════════════════════════════════════════════════════════════
# Orchestrator tests
# ═══════════════════════════════════════════════════════════════════════

class TestOrchestrator:
    def test_routes_policy_to_legal(self):
        doc = _make_doc("1. Clause one. 2. Clause two.", DocType.POLICY)
        result = ChunkingOrchestrator().process(doc)
        assert result.strategy_name == "legal"

    def test_routes_report_to_report(self):
        doc = _make_doc("SUMMARY\n\nSome text.", DocType.REPORT)
        result = ChunkingOrchestrator().process(doc)
        assert result.strategy_name == "report"

    def test_routes_xlsx_to_spreadsheet(self):
        doc = _make_doc("A\tB\n1\t2", DocType.SPREADSHEET)
        doc.source_type = SourceType.XLSX
        result = ChunkingOrchestrator().process(doc)
        assert result.strategy_name == "spreadsheet"

    def test_routes_transcript_to_meeting(self):
        turns = [SpeakerTurn("X", "Hello.", 0, 1000)]
        doc = _make_doc(
            "Hello.",
            DocType.TRANSCRIPT,
            structure=StructureMetadata(speaker_turns=turns),
        )
        result = ChunkingOrchestrator().process(doc)
        assert result.strategy_name == "meeting"

    def test_explicit_strategy_override(self):
        doc = _make_doc("Some text.", DocType.REPORT)
        result = ChunkingOrchestrator().process(doc, strategy_name="fallback_token")
        assert result.strategy_name == "fallback_token"

    def test_validation_runs(self):
        doc = _make_doc("Some text that should produce at least one chunk.", DocType.REPORT)
        result = ChunkingOrchestrator().process(doc)
        assert result.validation is not None


# ═══════════════════════════════════════════════════════════════════════
# Validation tests
# ═══════════════════════════════════════════════════════════════════════

class TestValidation:
    def test_empty_chunks_fails(self):
        result = run_default_checks([], ChunkingConfig())
        assert not result.passed

    def test_valid_chunks_pass(self):
        chunks = [
            Chunk(
                chunk_id="c1", doc_id="d1", chunk_type=ChunkType.PARAGRAPH,
                text="A valid chunk of text. " * 10,
                token_count=50, language="en",
                start_offset=0, end_offset=100,
                section_title="Intro",
            )
        ]
        result = run_default_checks(chunks, ChunkingConfig())
        assert result.passed

    def test_missing_doc_id_fails(self):
        chunks = [
            Chunk(
                chunk_id="c1", doc_id="", chunk_type=ChunkType.PARAGRAPH,
                text="Some text.", token_count=10, language="en",
            )
        ]
        result = run_default_checks(chunks, ChunkingConfig())
        assert not result.passed


# ═══════════════════════════════════════════════════════════════════════
# Token limit tests
# ═══════════════════════════════════════════════════════════════════════

class TestTokenLimits:
    def test_no_chunk_exceeds_max_tokens(self):
        config = ChunkingConfig(max_tokens=200)
        doc = _make_doc("word " * 2000, DocType.REPORT)
        chunks = FallbackTokenChunker(config).chunk(doc)
        # Allow small margin for sentence boundary alignment
        for c in chunks:
            assert c.token_count <= config.max_tokens * 1.15, (
                f"Chunk {c.chunk_id} has {c.token_count} tokens (max={config.max_tokens})"
            )
