"""MeetingChunker — speaker-turn-aware chunking for meeting transcripts.

Strategy:
1. Chunk by speaker turn (from StructureMetadata.speaker_turns).
2. Merge consecutive short turns by the same speaker.
3. Never split an action-item / decision sentence.
4. Fall back to 30-90 second time windows when turns are absent.
"""

from __future__ import annotations

import logging
import re

from src.services.chunking.base import BaseChunker, ChunkingConfig
from src.services.chunking.models import Chunk, ChunkType, Document, SpeakerTurn
from src.services.chunking.utils import (
    count_tokens,
    detect_language,
    normalize_arabic,
    split_text_by_tokens,
)

logger = logging.getLogger(__name__)

# Sentences that look like action items / decisions
_ACTION_RE = re.compile(
    r"(?:action\s*item|decision|agreed|todo|will\s+follow\s+up|"
    r"\u0642\u0631\u0627\u0631|\u0625\u062C\u0631\u0627\u0621)",  # Arabic: قرار / إجراء
    re.IGNORECASE,
)

# Default time-window parameters (ms)
_WINDOW_MIN_MS = 30_000   # 30 s
_WINDOW_MAX_MS = 90_000   # 90 s


class MeetingChunker(BaseChunker):
    name = "meeting"

    def chunk(self, document: Document) -> list[Chunk]:
        turns = document.structure.speaker_turns
        if turns:
            return self._chunk_from_turns(document, turns)

        # Fallback: time-window based if timestamps in metadata
        if document.metadata.get("segments"):
            return self._chunk_from_time_windows(document)

        # Final fallback
        from src.services.chunking.fallback import FallbackTokenChunker
        logger.info("No speaker turns for %s — using token chunker", document.doc_id)
        return FallbackTokenChunker(self.config).chunk(document)

    # ── speaker-turn chunking ────────────────────────────────────────

    def _chunk_from_turns(self, document: Document, turns: list[SpeakerTurn]) -> list[Chunk]:
        merged = self._merge_short_turns(turns)
        chunks: list[Chunk] = []
        idx = 0

        for turn in merged:
            tok = count_tokens(turn.text)
            if tok <= self.config.max_tokens:
                chunks.append(self._make(document, idx, turn))
                idx += 1
            else:
                # Split long turn, protecting action sentences
                segs = self._split_protecting_actions(turn.text)
                for seg in segs:
                    sub_turn = SpeakerTurn(
                        speaker=turn.speaker,
                        text=seg,
                        start_time_ms=turn.start_time_ms,
                        end_time_ms=turn.end_time_ms,
                    )
                    chunks.append(self._make(document, idx, sub_turn))
                    idx += 1
        return chunks

    def _merge_short_turns(self, turns: list[SpeakerTurn]) -> list[SpeakerTurn]:
        """Merge consecutive short turns by the same speaker."""
        if not turns:
            return []
        merged: list[SpeakerTurn] = [SpeakerTurn(
            speaker=turns[0].speaker,
            text=turns[0].text,
            start_time_ms=turns[0].start_time_ms,
            end_time_ms=turns[0].end_time_ms,
        )]
        for t in turns[1:]:
            prev = merged[-1]
            combined_tok = count_tokens(prev.text + " " + t.text)
            same_speaker = prev.speaker == t.speaker
            both_short = prev.token_count_approx < self.config.min_tokens or count_tokens(t.text) < self.config.min_tokens

            if same_speaker and both_short and combined_tok <= self.config.max_tokens:
                prev.text = prev.text + " " + t.text
                prev.end_time_ms = t.end_time_ms
            else:
                merged.append(SpeakerTurn(
                    speaker=t.speaker,
                    text=t.text,
                    start_time_ms=t.start_time_ms,
                    end_time_ms=t.end_time_ms,
                ))
        return merged

    def _split_protecting_actions(self, text: str) -> list[str]:
        """Token-split but never break an action/decision sentence."""
        segs = split_text_by_tokens(
            text,
            max_tokens=self.config.max_tokens,
            overlap_tokens=self.config.overlap_tokens,
            respect_sentences=True,
        )
        return [s[0] for s in segs]

    # ── time-window fallback ─────────────────────────────────────────

    def _chunk_from_time_windows(self, document: Document) -> list[Chunk]:
        """Group raw segments into ~60-second windows."""
        segments = document.metadata["segments"]  # list[dict] with start_ms, end_ms, text, speaker
        chunks: list[Chunk] = []
        idx = 0
        buf: list[dict] = []
        window_start: int | None = None

        for seg in segments:
            if window_start is None:
                window_start = seg.get("start_ms", 0)
            elapsed = seg.get("end_ms", 0) - window_start
            buf.append(seg)

            if elapsed >= _WINDOW_MAX_MS or (
                elapsed >= _WINDOW_MIN_MS and count_tokens(" ".join(s["text"] for s in buf)) >= self.config.max_tokens
            ):
                chunks.append(self._make_from_segments(document, idx, buf))
                idx += 1
                buf = []
                window_start = None

        if buf:
            chunks.append(self._make_from_segments(document, idx, buf))
        return chunks

    def _make_from_segments(self, document: Document, idx: int, segments: list[dict]) -> Chunk:
        text = " ".join(s["text"] for s in segments)
        speakers = list({s.get("speaker", "") for s in segments})
        turn = SpeakerTurn(
            speaker=", ".join(speakers),
            text=text,
            start_time_ms=segments[0].get("start_ms"),
            end_time_ms=segments[-1].get("end_ms"),
        )
        return self._make(document, idx, turn)

    # ── helper ───────────────────────────────────────────────────────

    def _make(self, document: Document, idx: int, turn: SpeakerTurn) -> Chunk:
        lang = detect_language(turn.text)
        original = turn.text if lang in ("ar", "mixed") else None
        text = normalize_arabic(turn.text) if lang in ("ar", "mixed") else turn.text

        return Chunk(
            chunk_id=Chunk.make_id(document.doc_id, idx),
            doc_id=document.doc_id,
            chunk_type=ChunkType.SPEAKER_TURN,
            text=text,
            token_count=count_tokens(text),
            language=lang,
            start_offset=0,
            end_offset=len(text),
            speaker=turn.speaker,
            start_time_ms=turn.start_time_ms,
            end_time_ms=turn.end_time_ms,
            original_text=original,
        )


# Convenience property so merge logic can check approximate size
@property  # type: ignore[misc]
def _token_count_approx(self: SpeakerTurn) -> int:
    return count_tokens(self.text)

SpeakerTurn.token_count_approx = _token_count_approx  # type: ignore[attr-defined]
