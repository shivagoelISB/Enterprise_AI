"""Unit tests for hierarchical chunking — grouping and summarisation."""

from __future__ import annotations

import pytest

from src.services.chunking.hierarchy import (
    HierarchicalResult,
    SectionGroup,
    build_hierarchy,
    group_chunks,
    summarize_document,
    summarize_sections,
)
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


def _make_chunk(idx: int, doc_id: str = "d1", **kwargs) -> Chunk:
    defaults = dict(
        chunk_id=f"{doc_id}::c{idx:04d}",
        doc_id=doc_id,
        chunk_type=ChunkType.PARAGRAPH,
        text=f"Chunk {idx} content. " * 20,
        token_count=100,
        language="en",
        start_offset=idx * 100,
        end_offset=(idx + 1) * 100,
    )
    defaults.update(kwargs)
    return Chunk(**defaults)


# ═══════════════════════════════════════════════════════════════════════
# Grouping tests
# ═══════════════════════════════════════════════════════════════════════

class TestLegalGrouping:
    def test_groups_by_top_level_clause(self):
        chunks = [
            _make_chunk(0, clause_id="1", chunk_type=ChunkType.CLAUSE),
            _make_chunk(1, clause_id="1.1", chunk_type=ChunkType.CLAUSE),
            _make_chunk(2, clause_id="1.2", chunk_type=ChunkType.CLAUSE),
            _make_chunk(3, clause_id="2", chunk_type=ChunkType.CLAUSE),
            _make_chunk(4, clause_id="2.1", chunk_type=ChunkType.CLAUSE),
            _make_chunk(5, clause_id="3", chunk_type=ChunkType.CLAUSE),
        ]
        doc = Document(
            doc_id="d1", source_type=SourceType.PDF, doc_type=DocType.POLICY,
            title="Test", language="en", text="",
        )
        groups = group_chunks(chunks, doc)
        assert len(groups) == 3  # clauses 1, 2, 3
        assert groups[0].label == "Clause 1"
        assert len(groups[0].chunks) == 3  # 1, 1.1, 1.2
        assert len(groups[1].chunks) == 2  # 2, 2.1
        assert len(groups[2].chunks) == 1  # 3

    def test_preamble_group(self):
        chunks = [
            _make_chunk(0),  # no clause_id, no section_title
            _make_chunk(1, clause_id="1", chunk_type=ChunkType.CLAUSE),
        ]
        doc = Document(
            doc_id="d1", source_type=SourceType.PDF, doc_type=DocType.POLICY,
            title="Test", language="en", text="",
        )
        groups = group_chunks(chunks, doc)
        assert any("Preamble" in g.label for g in groups)


class TestReportGrouping:
    def test_groups_by_section_title(self):
        chunks = [
            _make_chunk(0, section_title="Introduction"),
            _make_chunk(1, section_title="Introduction"),
            _make_chunk(2, section_title="Analysis"),
            _make_chunk(3, section_title="Conclusion"),
        ]
        doc = Document(
            doc_id="d1", source_type=SourceType.PDF, doc_type=DocType.REPORT,
            title="Test", language="en", text="",
        )
        groups = group_chunks(chunks, doc)
        assert len(groups) == 3
        assert groups[0].label == "Introduction"
        assert len(groups[0].chunks) == 2


class TestSpreadsheetGrouping:
    def test_groups_by_sheet(self):
        chunks = [
            _make_chunk(0, sheet_name="Finance", chunk_type=ChunkType.TABLE),
            _make_chunk(1, sheet_name="Finance", chunk_type=ChunkType.TABLE),
            _make_chunk(2, sheet_name="HR", chunk_type=ChunkType.TABLE),
        ]
        doc = Document(
            doc_id="d1", source_type=SourceType.XLSX, doc_type=DocType.SPREADSHEET,
            title="Test", language="en", text="",
        )
        groups = group_chunks(chunks, doc)
        assert len(groups) == 2
        assert any("Finance" in g.label for g in groups)


class TestSlideGrouping:
    def test_groups_slides(self):
        chunks = [_make_chunk(i, slide_no=i + 1, chunk_type=ChunkType.SLIDE) for i in range(7)]
        doc = Document(
            doc_id="d1", source_type=SourceType.PPTX, doc_type=DocType.SLIDES,
            title="Test", language="en", text="",
        )
        groups = group_chunks(chunks, doc)
        assert len(groups) == 2  # 4 + 3
        assert "1" in groups[0].label and "4" in groups[0].label


class TestMeetingGrouping:
    def test_groups_by_topic_windows(self):
        chunks = [
            _make_chunk(i, speaker=f"Speaker_{i % 3}", chunk_type=ChunkType.SPEAKER_TURN)
            for i in range(12)
        ]
        doc = Document(
            doc_id="d1", source_type=SourceType.TRANSCRIPT, doc_type=DocType.TRANSCRIPT,
            title="Test", language="en", text="",
        )
        groups = group_chunks(chunks, doc)
        assert len(groups) >= 2
        assert all(g.chunks for g in groups)


class TestFallbackGrouping:
    def test_page_based_grouping(self):
        chunks = [
            _make_chunk(0, page_no=1),
            _make_chunk(1, page_no=1),
            _make_chunk(2, page_no=2),
            _make_chunk(3, page_no=3),
        ]
        doc = Document(
            doc_id="d1", source_type=SourceType.PDF, doc_type=DocType.INTERNAL_COMMUNICATION,
            title="Test", language="en", text="",
        )
        groups = group_chunks(chunks, doc)
        # Should create section-based groups (report path)
        assert len(groups) >= 1


# ═══════════════════════════════════════════════════════════════════════
# build_hierarchy tests (without LLM)
# ═══════════════════════════════════════════════════════════════════════

class TestBuildHierarchy:
    def test_no_summarize(self):
        chunks = [
            _make_chunk(0, clause_id="1", chunk_type=ChunkType.CLAUSE),
            _make_chunk(1, clause_id="2", chunk_type=ChunkType.CLAUSE),
        ]
        doc = Document(
            doc_id="d1", source_type=SourceType.PDF, doc_type=DocType.POLICY,
            title="Test", language="en", text="",
        )
        result = build_hierarchy(chunks, doc, summarize=False)
        assert isinstance(result, HierarchicalResult)
        assert len(result.micro_chunks) == 2
        assert len(result.section_groups) == 2
        assert result.document_summary == ""  # no LLM called

    def test_with_mock_llm(self):
        chunks = [
            _make_chunk(0, clause_id="1", chunk_type=ChunkType.CLAUSE),
            _make_chunk(1, clause_id="2", chunk_type=ChunkType.CLAUSE),
        ]
        doc = Document(
            doc_id="d1", source_type=SourceType.PDF, doc_type=DocType.POLICY,
            title="Test", language="en", text="",
        )
        mock_llm = lambda prompt, system: "Mock summary."
        result = build_hierarchy(chunks, doc, summarize=True, llm_fn=mock_llm)
        assert all(g.summary == "Mock summary." for g in result.section_groups)
        assert result.document_summary == "Mock summary."


# ═══════════════════════════════════════════════════════════════════════
# Summarization tests (mocked LLM)
# ═══════════════════════════════════════════════════════════════════════

class TestSummarization:
    def test_section_summaries(self):
        groups = [
            SectionGroup(
                group_id="g1", doc_id="d1", label="Clause 1",
                doc_type=DocType.POLICY,
                chunks=[_make_chunk(0)], token_count=100,
            ),
            SectionGroup(
                group_id="g2", doc_id="d1", label="Clause 2",
                doc_type=DocType.POLICY,
                chunks=[_make_chunk(1)], token_count=100,
            ),
        ]
        mock_llm = lambda p, s: f"Summary of {len(p)} chars."
        result = summarize_sections(groups, DocType.POLICY, llm_fn=mock_llm)
        assert all(g.summary for g in result)

    def test_document_summary(self):
        groups = [
            SectionGroup(
                group_id="g1", doc_id="d1", label="Intro",
                doc_type=DocType.REPORT, chunks=[], summary="Intro summary.",
            ),
            SectionGroup(
                group_id="g2", doc_id="d1", label="Analysis",
                doc_type=DocType.REPORT, chunks=[], summary="Analysis summary.",
            ),
        ]
        doc = Document(
            doc_id="d1", source_type=SourceType.PDF, doc_type=DocType.REPORT,
            title="Q1 Report", language="en", text="",
        )
        mock_llm = lambda p, s: "Executive summary."
        result = summarize_document(groups, doc, llm_fn=mock_llm)
        assert result == "Executive summary."

    def test_no_summaries_skips_doc_summary(self):
        groups = [
            SectionGroup(
                group_id="g1", doc_id="d1", label="Empty",
                doc_type=DocType.REPORT, chunks=[], summary="",
            ),
        ]
        doc = Document(
            doc_id="d1", source_type=SourceType.PDF, doc_type=DocType.REPORT,
            title="Test", language="en", text="",
        )
        mock_llm = lambda p, s: "Should not be called."
        result = summarize_document(groups, doc, llm_fn=mock_llm)
        assert result == ""
