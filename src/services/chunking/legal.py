"""LegalChunker — clause-aware splitting for policies, contracts, and compliance docs.

Priority order:
1. Split on detected clause boundaries (regex).
2. Never break a clause if it fits within max_tokens.
3. Merge tiny clauses with their neighbour when below min_tokens.
4. Fall back to token-window chunking when no structure is detected.
"""

from __future__ import annotations

import logging
import re

from src.services.chunking.base import BaseChunker, ChunkingConfig
from src.services.chunking.fallback import FallbackTokenChunker
from src.services.chunking.models import Chunk, ChunkType, Document
from src.services.chunking.utils import (
    CLAUSE_AR_RE,
    CLAUSE_EN_RE,
    HEADING_AR_RE,
    HEADING_EN_RE,
    count_tokens,
    detect_language,
    find_page_for_offset,
    normalize_arabic,
    split_text_by_tokens,
)

logger = logging.getLogger(__name__)

# Combined clause/heading boundary pattern
_BOUNDARY_RE = re.compile(
    r"(?:"
    + HEADING_EN_RE.pattern + r"|"
    + HEADING_AR_RE.pattern + r"|"
    + CLAUSE_EN_RE.pattern + r"|"
    + CLAUSE_AR_RE.pattern
    + r")",
    re.MULTILINE,
)


def _extract_label(matched_text: str) -> str:
    """Extract a clause/section label from the matched heading text."""
    # Try to pull out a number like "1", "3.2", or Arabic numeral sequence
    m = re.search(r"[\d\u0660-\u0669]+(?:[.\-/][\d\u0660-\u0669]+)*", matched_text)
    return m.group() if m else matched_text.strip()[:40]


def _split_on_clauses(text: str) -> list[tuple[str, str, int]]:
    """Return list of (clause_id_or_empty, clause_text, start_offset)."""
    matches = list(_BOUNDARY_RE.finditer(text))
    if not matches:
        return []

    sections: list[tuple[str, str, int]] = []
    for i, m in enumerate(matches):
        start = m.start()
        end = matches[i + 1].start() if i + 1 < len(matches) else len(text)
        clause_label = _extract_label(m.group())
        sections.append((clause_label, text[start:end].strip(), start))

    # Capture any text before the first match as a preamble
    if matches and matches[0].start() > 0:
        preamble = text[: matches[0].start()].strip()
        if preamble:
            sections.insert(0, ("", preamble, 0))
    return sections


class LegalChunker(BaseChunker):
    name = "legal"

    def chunk(self, document: Document) -> list[Chunk]:
        # Try structure from pre-parsed clauses first
        if document.structure.clauses:
            return self._chunk_from_structure(document)

        # Try regex-based clause detection
        sections = _split_on_clauses(document.text)
        if len(sections) >= 2:
            return self._chunk_from_regex(document, sections)

        # Fallback
        logger.info("No legal structure detected for %s — falling back to token chunker", document.doc_id)
        return FallbackTokenChunker(self.config).chunk(document)

    # ── from pre-parsed structure ────────────────────────────────────

    def _chunk_from_structure(self, document: Document) -> list[Chunk]:
        raw_chunks: list[Chunk] = []
        for idx, clause in enumerate(document.structure.clauses):
            lang = detect_language(clause.text)
            original = clause.text if lang in ("ar", "mixed") else None
            text = normalize_arabic(clause.text) if lang in ("ar", "mixed") else clause.text

            raw_chunks.append(Chunk(
                chunk_id=Chunk.make_id(document.doc_id, idx),
                doc_id=document.doc_id,
                chunk_type=ChunkType.CLAUSE,
                text=text,
                token_count=count_tokens(text),
                language=lang,
                start_offset=clause.start_offset,
                end_offset=clause.end_offset,
                clause_id=clause.clause_id,
                page_no=find_page_for_offset(document.structure.pages, clause.start_offset),
                original_text=original,
            ))
        return self._merge_and_split(raw_chunks, document)

    # ── from regex detection ─────────────────────────────────────────

    def _chunk_from_regex(
        self,
        document: Document,
        sections: list[tuple[str, str, int]],
    ) -> list[Chunk]:
        raw_chunks: list[Chunk] = []
        for idx, (clause_id, text, start) in enumerate(sections):
            lang = detect_language(text)
            original = text if lang in ("ar", "mixed") else None
            if lang in ("ar", "mixed"):
                text = normalize_arabic(text)

            raw_chunks.append(Chunk(
                chunk_id=Chunk.make_id(document.doc_id, idx),
                doc_id=document.doc_id,
                chunk_type=ChunkType.CLAUSE,
                text=text,
                token_count=count_tokens(text),
                language=lang,
                start_offset=start,
                end_offset=start + len(text),
                clause_id=clause_id or None,
                page_no=find_page_for_offset(document.structure.pages, start),
                original_text=original,
            ))
        return self._merge_and_split(raw_chunks, document)

    # ── merge tiny / split oversized ─────────────────────────────────

    def _merge_and_split(self, chunks: list[Chunk], document: Document) -> list[Chunk]:
        """Post-process: merge undersized clauses, split oversized ones.

        Only merge adjacent chunks when the buffer is undersized AND the
        next chunk lacks its own clause_id (i.e. it's a continuation, not
        a distinct numbered clause).
        """
        merged: list[Chunk] = []
        buf: Chunk | None = None

        for c in chunks:
            if buf is None:
                buf = c
                continue
            if buf.token_count < self.config.min_tokens and not c.clause_id:
                buf = self._merge_pair(buf, c, document.doc_id, len(merged))
            else:
                merged.append(buf)
                buf = c
        if buf is not None:
            merged.append(buf)

        # split oversized
        result: list[Chunk] = []
        for c in merged:
            if c.token_count > self.config.max_tokens:
                result.extend(self._split_oversized(c, document))
            else:
                result.append(c)

        # re-index
        for i, c in enumerate(result):
            c.chunk_id = Chunk.make_id(document.doc_id, i)
        return result

    @staticmethod
    def _merge_pair(a: Chunk, b: Chunk, doc_id: str, idx: int) -> Chunk:
        text = a.text + "\n" + b.text
        return Chunk(
            chunk_id=Chunk.make_id(doc_id, idx),
            doc_id=doc_id,
            chunk_type=a.chunk_type,
            text=text,
            token_count=count_tokens(text),
            language=detect_language(text),
            start_offset=a.start_offset,
            end_offset=b.end_offset,
            clause_id=a.clause_id,
            page_no=a.page_no,
            section_title=a.section_title,
            original_text=(a.original_text or "") + "\n" + (b.original_text or "") if a.original_text or b.original_text else None,
        )

    def _split_oversized(self, chunk: Chunk, document: Document) -> list[Chunk]:
        segments = split_text_by_tokens(
            chunk.text,
            max_tokens=self.config.max_tokens,
            overlap_tokens=self.config.overlap_tokens,
        )
        out: list[Chunk] = []
        for i, (seg, s, e) in enumerate(segments):
            out.append(Chunk(
                chunk_id="",  # will be re-indexed
                doc_id=chunk.doc_id,
                chunk_type=chunk.chunk_type,
                text=seg,
                token_count=count_tokens(seg),
                language=chunk.language,
                start_offset=chunk.start_offset + s,
                end_offset=chunk.start_offset + e,
                clause_id=chunk.clause_id,
                page_no=chunk.page_no,
                section_title=chunk.section_title,
                parent_chunk_id=chunk.chunk_id if i > 0 else None,
            ))
        return out
