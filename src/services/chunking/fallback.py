"""FallbackTokenChunker — generic token-window chunker with overlap.

Used when no specialised strategy applies, or as the inner fallback
for other chunkers when structural signals are weak.
"""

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


class FallbackTokenChunker(BaseChunker):
    name = "fallback_token"

    def __init__(self, config: ChunkingConfig | None = None):
        super().__init__(config)

    def chunk(self, document: Document) -> list[Chunk]:
        segments = split_text_by_tokens(
            document.text,
            max_tokens=self.config.max_tokens,
            overlap_tokens=self.config.overlap_tokens,
            respect_sentences=self.config.respect_sentences,
        )
        chunks: list[Chunk] = []
        for idx, (seg_text, start, end) in enumerate(segments):
            lang = detect_language(seg_text)
            original = seg_text if lang in ("ar", "mixed") else None
            if lang in ("ar", "mixed"):
                seg_text = normalize_arabic(seg_text)

            chunks.append(Chunk(
                chunk_id=Chunk.make_id(document.doc_id, idx),
                doc_id=document.doc_id,
                chunk_type=ChunkType.FALLBACK,
                text=seg_text,
                token_count=count_tokens(seg_text),
                language=lang,
                start_offset=start,
                end_offset=end,
                original_text=original,
            ))
        logger.debug("FallbackTokenChunker produced %d chunks for %s", len(chunks), document.doc_id)
        return chunks
