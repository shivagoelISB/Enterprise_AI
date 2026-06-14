"""ReportChunker — heading-aware chunking for reports, memos, and internal comms.

Strategy:
1. Split on headings / subheadings (regex or pre-parsed).
2. Group related paragraphs under the same heading.
3. Preserve page / section metadata.
4. Fall back to token-window chunking with overlap when structure is absent.
"""

from __future__ import annotations

import logging

from src.services.chunking.base import BaseChunker, ChunkingConfig
from src.services.chunking.fallback import FallbackTokenChunker
from src.services.chunking.models import Chunk, ChunkType, Document
from src.services.chunking.utils import (
    REPORT_HEADING_RE,
    count_tokens,
    detect_language,
    find_page_for_offset,
    normalize_arabic,
    split_paragraphs,
    split_text_by_tokens,
)

logger = logging.getLogger(__name__)


def _split_on_headings(text: str) -> list[tuple[str, str, int]]:
    """Return (heading_title, body, start_offset) tuples."""
    matches = list(REPORT_HEADING_RE.finditer(text))
    if not matches:
        return []

    sections: list[tuple[str, str, int]] = []

    # Preamble before first heading
    if matches[0].start() > 0:
        pre = text[: matches[0].start()].strip()
        if pre:
            sections.append(("", pre, 0))

    for i, m in enumerate(matches):
        title = m.group().strip()
        body_start = m.end()
        body_end = matches[i + 1].start() if i + 1 < len(matches) else len(text)
        body = text[body_start:body_end].strip()
        if body:
            sections.append((title, body, m.start()))
    return sections


class ReportChunker(BaseChunker):
    name = "report"

    def chunk(self, document: Document) -> list[Chunk]:
        # Try pre-parsed headings
        if document.structure.headings:
            return self._chunk_from_structure(document)

        # Try regex detection
        sections = _split_on_headings(document.text)
        if len(sections) >= 2:
            return self._chunk_sections(document, sections)

        # Paragraph-based fallback
        paragraphs = split_paragraphs(document.text)
        if len(paragraphs) >= 3:
            return self._chunk_paragraphs(document, paragraphs)

        # Final fallback
        logger.info("No report structure for %s — using token chunker", document.doc_id)
        return FallbackTokenChunker(self.config).chunk(document)

    # ── from pre-parsed headings ─────────────────────────────────────

    def _chunk_from_structure(self, document: Document) -> list[Chunk]:
        headings = document.structure.headings
        sections: list[tuple[str, str, int]] = []
        for i, h in enumerate(headings):
            end = headings[i + 1].start_offset if i + 1 < len(headings) else len(document.text)
            body = document.text[h.end_offset:end].strip()
            if body:
                sections.append((h.text, body, h.start_offset))
        return self._chunk_sections(document, sections)

    # ── section-level chunking ───────────────────────────────────────

    def _chunk_sections(
        self,
        document: Document,
        sections: list[tuple[str, str, int]],
    ) -> list[Chunk]:
        chunks: list[Chunk] = []
        idx = 0
        for title, body, start in sections:
            # If section fits, emit as single chunk
            if count_tokens(body) <= self.config.max_tokens:
                chunks.append(self._make_chunk(document, idx, body, start, title))
                idx += 1
            else:
                # Sub-split by token window
                segs = split_text_by_tokens(
                    body,
                    max_tokens=self.config.max_tokens,
                    overlap_tokens=self.config.overlap_tokens,
                )
                for seg_text, s, e in segs:
                    chunks.append(self._make_chunk(document, idx, seg_text, start + s, title))
                    idx += 1
        return chunks

    # ── paragraph-level chunking ─────────────────────────────────────

    def _chunk_paragraphs(self, document: Document, paragraphs: list[str]) -> list[Chunk]:
        chunks: list[Chunk] = []
        buf: list[str] = []
        buf_tokens = 0
        idx = 0
        offset = 0

        for para in paragraphs:
            ptok = count_tokens(para)
            if buf_tokens + ptok > self.config.max_tokens and buf:
                text = "\n\n".join(buf)
                chunks.append(self._make_chunk(document, idx, text, offset, ""))
                idx += 1
                buf = []
                buf_tokens = 0
                offset = document.text.find(para, offset)
            buf.append(para)
            buf_tokens += ptok

        if buf:
            text = "\n\n".join(buf)
            chunks.append(self._make_chunk(document, idx, text, offset, ""))
        return chunks

    # ── helper ───────────────────────────────────────────────────────

    def _make_chunk(
        self,
        document: Document,
        idx: int,
        text: str,
        start: int,
        section_title: str,
    ) -> Chunk:
        lang = detect_language(text)
        original = text if lang in ("ar", "mixed") else None
        if lang in ("ar", "mixed"):
            text = normalize_arabic(text)

        return Chunk(
            chunk_id=Chunk.make_id(document.doc_id, idx),
            doc_id=document.doc_id,
            chunk_type=ChunkType.PARAGRAPH,
            text=text,
            token_count=count_tokens(text),
            language=lang,
            start_offset=start,
            end_offset=start + len(text),
            section_title=section_title or None,
            page_no=find_page_for_offset(document.structure.pages, start),
            original_text=original,
        )
