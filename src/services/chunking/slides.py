"""SlideChunker — one slide → one chunk, with oversized-slide splitting."""

from __future__ import annotations

import logging

from src.services.chunking.base import BaseChunker, ChunkingConfig
from src.services.chunking.models import Chunk, ChunkType, Document
from src.services.chunking.utils import (
    count_tokens,
    detect_language,
    normalize_arabic,
    split_text_by_tokens,
)

logger = logging.getLogger(__name__)


class SlideChunker(BaseChunker):
    name = "slides"

    def chunk(self, document: Document) -> list[Chunk]:
        slides = document.structure.slides
        if not slides:
            # Treat whole text as one slide
            from src.services.chunking.fallback import FallbackTokenChunker
            logger.info("No slide structure for %s — falling back", document.doc_id)
            return FallbackTokenChunker(self.config).chunk(document)

        chunks: list[Chunk] = []
        idx = 0
        for slide in slides:
            body = f"{slide.title}\n{slide.body}".strip()
            if not body:
                continue

            tok = count_tokens(body)
            if tok <= self.config.max_tokens:
                chunks.append(self._make(document, idx, body, slide.slide_no, slide.title))
                idx += 1
            else:
                # Split oversized slide
                segs = split_text_by_tokens(
                    body,
                    max_tokens=self.config.max_tokens,
                    overlap_tokens=self.config.overlap_tokens,
                )
                for seg_text, _, _ in segs:
                    chunks.append(self._make(document, idx, seg_text, slide.slide_no, slide.title))
                    idx += 1
        return chunks

    def _make(
        self,
        document: Document,
        idx: int,
        text: str,
        slide_no: int,
        title: str,
    ) -> Chunk:
        lang = detect_language(text)
        original = text if lang in ("ar", "mixed") else None
        if lang in ("ar", "mixed"):
            text = normalize_arabic(text)

        return Chunk(
            chunk_id=Chunk.make_id(document.doc_id, idx),
            doc_id=document.doc_id,
            chunk_type=ChunkType.SLIDE,
            text=text,
            token_count=count_tokens(text),
            language=lang,
            start_offset=0,
            end_offset=len(text),
            slide_no=slide_no,
            section_title=title or None,
            original_text=original,
        )
