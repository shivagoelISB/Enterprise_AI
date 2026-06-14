"""Chunk validation — structural, governance, and quality checks."""

from __future__ import annotations

import logging
from collections import Counter

from src.services.chunking.base import ChunkingConfig, ValidationResult
from src.services.chunking.models import Chunk

logger = logging.getLogger(__name__)


def run_default_checks(chunks: list[Chunk], config: ChunkingConfig) -> ValidationResult:
    """Run the full suite of structural, governance, and quality checks."""
    result = ValidationResult()
    if not chunks:
        result.add("non_empty_output", False, "error", "Chunker produced zero chunks")
        return result

    _structural_checks(chunks, config, result)
    _governance_checks(chunks, result)
    _quality_checks(chunks, config, result)
    return result


# ── structural ───────────────────────────────────────────────────────

def _structural_checks(chunks: list[Chunk], config: ChunkingConfig, result: ValidationResult):
    tokens = [c.token_count for c in chunks]
    avg_tok = sum(tokens) / len(tokens)
    oversized = sum(1 for t in tokens if t > config.max_tokens)
    undersized = sum(1 for t in tokens if t < config.min_tokens)

    result.add(
        "avg_token_size",
        config.min_tokens <= avg_tok <= config.max_tokens,
        "warning",
        f"avg={avg_tok:.0f}, target=[{config.min_tokens}, {config.max_tokens}]",
    )
    result.add(
        "oversized_chunks",
        oversized == 0,
        "warning",
        f"{oversized}/{len(chunks)} chunks exceed {config.max_tokens} tokens",
    )
    result.add(
        "undersized_chunks",
        undersized <= len(chunks) * 0.20,
        "warning",
        f"{undersized}/{len(chunks)} chunks below {config.min_tokens} tokens",
    )

    # Sentence-break rate: how many chunks end on sentence punctuation?
    sent_endings = sum(
        1 for c in chunks if c.text.rstrip().endswith((".", "!", "?", "\u06D4", "\u061F"))
    )
    pct_sent = sent_endings / len(chunks)
    result.add(
        "sentence_break_rate",
        pct_sent >= 0.5,
        "info",
        f"{pct_sent:.0%} of chunks end on a sentence boundary",
    )


# ── governance ───────────────────────────────────────────────────────

def _governance_checks(chunks: list[Chunk], result: ValidationResult):
    missing_doc_id = sum(1 for c in chunks if not c.doc_id)
    result.add(
        "doc_id_traceability",
        missing_doc_id == 0,
        "error",
        f"{missing_doc_id} chunks missing doc_id",
    )

    # Positional traceability — at least offset OR timestamp present
    no_position = sum(
        1 for c in chunks
        if c.start_offset == 0 and c.end_offset == 0
        and c.start_time_ms is None and c.page_no is None
    )
    result.add(
        "positional_traceability",
        no_position <= len(chunks) * 0.10,
        "warning",
        f"{no_position}/{len(chunks)} chunks have no positional trace",
    )

    # Citation metadata (section_title, clause_id, slide_no, speaker, sheet_name)
    no_context = sum(
        1 for c in chunks
        if c.section_title is None
        and c.clause_id is None
        and c.slide_no is None
        and c.speaker is None
        and c.sheet_name is None
    )
    pct_no_ctx = no_context / len(chunks)
    result.add(
        "citation_metadata",
        pct_no_ctx <= 0.50,
        "warning",
        f"{pct_no_ctx:.0%} of chunks lack citation context (section/clause/speaker/sheet/slide)",
    )


# ── quality ──────────────────────────────────────────────────────────

def _quality_checks(chunks: list[Chunk], config: ChunkingConfig, result: ValidationResult):
    # Non-empty text
    empty = sum(1 for c in chunks if not c.text.strip())
    result.add(
        "non_empty_text",
        empty == 0,
        "error",
        f"{empty} chunks have empty text",
    )

    # Duplicate detection (exact text)
    text_counts = Counter(c.text for c in chunks)
    dupes = sum(1 for v in text_counts.values() if v > 1)
    result.add(
        "no_duplicates",
        dupes == 0,
        "warning",
        f"{dupes} distinct duplicate texts found",
    )

    # Overlap ratio sanity — overlap should not exceed configured fraction + tolerance
    # We approximate by checking consecutive chunk text overlap via longest common suffix/prefix
    if len(chunks) >= 2:
        high_overlap = 0
        for i in range(len(chunks) - 1):
            overlap_chars = _prefix_suffix_overlap(chunks[i].text, chunks[i + 1].text)
            ratio = overlap_chars / max(len(chunks[i].text), 1)
            if ratio > config.overlap_fraction + 0.10:
                high_overlap += 1
        result.add(
            "overlap_ratio",
            high_overlap <= len(chunks) * 0.10,
            "warning",
            f"{high_overlap} chunk pairs exceed expected overlap ratio",
        )


def _prefix_suffix_overlap(a: str, b: str) -> int:
    """Count characters of the longest suffix of *a* that is a prefix of *b*."""
    max_len = min(len(a), len(b))
    for length in range(max_len, 0, -1):
        if a[-length:] == b[:length]:
            return length
    return 0
