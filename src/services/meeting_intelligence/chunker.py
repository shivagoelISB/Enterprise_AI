"""Stage 5 — Sliding-window chunker for transcript segments.

Produces text chunks suitable for embedding and indexing. Each chunk
prepends speaker labels so the LLM has conversational context.

Config (via constants — override through env or call kwargs):
    max_tokens:    400   approximate token budget per chunk
    overlap_tokens: 50   tokens of overlap between consecutive chunks

Token approximation: len(text.split()) * 1.33
"""

import os
import uuid
from dataclasses import dataclass, field
from typing import List

from src.services.meeting_intelligence.merger import MergedSegment

MAX_TOKENS     = int(os.getenv("CHUNK_MAX_TOKENS",     "400"))
OVERLAP_TOKENS = int(os.getenv("CHUNK_OVERLAP_TOKENS", "50"))


def _approx_tokens(text: str) -> int:
    return int(len(text.split()) * 1.33)


def _dominant_speaker(segments: List[MergedSegment]) -> str:
    counts: dict[str, int] = {}
    for s in segments:
        counts[s.speaker_label] = counts.get(s.speaker_label, 0) + 1
    return max(counts, key=counts.__getitem__) if counts else "UNKNOWN"


@dataclass
class TranscriptChunk:
    chunk_id: str
    meeting_id: str
    speaker_label: str          # dominant speaker in window
    start_time_ms: int
    end_time_ms: int
    text: str                   # "[SPEAKER_00]: … [SPEAKER_01]: …"


def chunk_segments(
    segments: List[MergedSegment],
    meeting_id: str,
    max_tokens: int = MAX_TOKENS,
    overlap_tokens: int = OVERLAP_TOKENS,
) -> List[TranscriptChunk]:
    """Produce sliding-window chunks from a list of merged transcript segments.

    Args:
        segments:       Ordered list of MergedSegment (output of merger.merge).
        meeting_id:     UUID string of the parent meeting.
        max_tokens:     Approximate max tokens per chunk.
        overlap_tokens: Approximate token overlap between consecutive chunks.

    Returns:
        List of TranscriptChunk ready for embedding.
    """
    if not segments:
        return []

    chunks: List[TranscriptChunk] = []
    window: List[MergedSegment] = []
    window_tokens = 0
    i = 0

    while i < len(segments):
        seg = segments[i]
        seg_tokens = _approx_tokens(seg.text)

        if window_tokens + seg_tokens > max_tokens and window:
            # Emit the current window as a chunk
            chunk_text = " ".join(
                f"[{s.speaker_label}]: {s.text}" for s in window
            )
            chunks.append(
                TranscriptChunk(
                    chunk_id=str(uuid.uuid4()),
                    meeting_id=meeting_id,
                    speaker_label=_dominant_speaker(window),
                    start_time_ms=window[0].start_time_ms,
                    end_time_ms=window[-1].end_time_ms,
                    text=chunk_text,
                )
            )

            # Roll back the window by overlap_tokens worth of segments
            overlap_remaining = overlap_tokens
            keep: List[MergedSegment] = []
            for s in reversed(window):
                t = _approx_tokens(s.text)
                if overlap_remaining <= 0:
                    break
                keep.insert(0, s)
                overlap_remaining -= t
            window = keep
            window_tokens = sum(_approx_tokens(s.text) for s in window)
        else:
            window.append(seg)
            window_tokens += seg_tokens
            i += 1

    # Emit any remaining segments as a final chunk
    if window:
        chunk_text = " ".join(f"[{s.speaker_label}]: {s.text}" for s in window)
        chunks.append(
            TranscriptChunk(
                chunk_id=str(uuid.uuid4()),
                meeting_id=meeting_id,
                speaker_label=_dominant_speaker(window),
                start_time_ms=window[0].start_time_ms,
                end_time_ms=window[-1].end_time_ms,
                text=chunk_text,
            )
        )

    return chunks
