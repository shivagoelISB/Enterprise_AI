"""Unit tests for unified document + meeting retrieval merging."""

from src.services.rag import retriever


def _doc_hit(chunk_id: str, raw_score: float) -> dict:
    return {
        "source_type": "document",
        "chunk_id": chunk_id,
        "doc_id": "policies/access.pdf",
        "page_num": 2,
        "source": "text",
        "text": "Document evidence about access controls.",
        "raw_score": raw_score,
    }


def _meeting_hit(chunk_id: str, raw_score: float) -> dict:
    return {
        "source_type": "meeting",
        "chunk_id": chunk_id,
        "doc_id": "meeting-123",
        "page_num": 0,
        "source": "transcript",
        "text": "Meeting evidence about remediation ownership.",
        "meeting_id": "meeting-123",
        "speaker_label": "SPEAKER_01",
        "start_time_ms": 1000,
        "end_time_ms": 9000,
        "raw_score": raw_score,
    }


def test_merge_preserves_document_results() -> None:
    chunks = retriever._merge([_doc_hit("doc-1", 0.8)], [], top_k=5)

    assert len(chunks) == 1
    assert chunks[0].source_type == "document"
    assert chunks[0].doc_id == "policies/access.pdf"
    assert chunks[0].page_num == 2
    assert chunks[0].source == "text"


def test_merge_preserves_meeting_metadata() -> None:
    chunks = retriever._merge([_meeting_hit("meeting-1", 0.9)], [], top_k=5)

    assert len(chunks) == 1
    assert chunks[0].source_type == "meeting"
    assert chunks[0].doc_id == "meeting-123"
    assert chunks[0].meeting_id == "meeting-123"
    assert chunks[0].speaker_label == "SPEAKER_01"
    assert chunks[0].start_time_ms == 1000
    assert chunks[0].end_time_ms == 9000
    assert chunks[0].source == "transcript"


def test_merge_ranks_documents_and_meetings_together() -> None:
    chunks = retriever._merge(
        [_doc_hit("doc-1", 0.2), _meeting_hit("meeting-1", 0.9)],
        [],
        top_k=5,
    )

    assert [chunk.source_type for chunk in chunks] == ["meeting", "document"]


def test_allowed_doc_ids_filters_only_documents() -> None:
    chunks = retriever._merge(
        [_doc_hit("doc-1", 0.8), _meeting_hit("meeting-1", 0.7)],
        [],
        top_k=5,
        allowed_doc_ids={"another-document.pdf"},
    )

    assert len(chunks) == 1
    assert chunks[0].source_type == "meeting"
