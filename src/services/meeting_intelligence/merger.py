"""Stage 4 — Merge Whisper transcript segments with pyannote speaker turns.

Strategy: maximum overlap — for each Whisper segment, find the diarization
turn with the greatest temporal overlap and assign that speaker label.

Confidence conversion: logprob (−∞, 0] → [0, 1]
    confidence = min(1.0, max(0.0, 1.0 + avg_logprob))
"""

from dataclasses import dataclass
from typing import List

from src.services.meeting_intelligence.diarizer import DiarizationTurn
from src.services.meeting_intelligence.transcriber import WhisperSegment


@dataclass
class MergedSegment:
    speaker_label: str
    start_time_ms: int
    end_time_ms: int
    text: str
    confidence: float     # 0.0 – 1.0


def _overlap(seg_start: float, seg_end: float, turn_start: float, turn_end: float) -> float:
    """Return the overlap duration in seconds between two intervals."""
    return max(0.0, min(seg_end, turn_end) - max(seg_start, turn_start))


def _logprob_to_confidence(avg_logprob: float) -> float:
    return min(1.0, max(0.0, 1.0 + avg_logprob))


def merge(
    whisper_segments: List[WhisperSegment],
    diarization_turns: List[DiarizationTurn],
) -> List[MergedSegment]:
    """Assign a speaker label to every Whisper segment.

    If no diarization turn overlaps a segment, it is assigned "UNKNOWN".

    Args:
        whisper_segments:   Output of transcriber.transcribe()
        diarization_turns:  Output of diarizer.diarize()

    Returns:
        List of MergedSegment in order of appearance.
    """
    results = []

    for seg in whisper_segments:
        best_speaker = "UNKNOWN"
        best_overlap = 0.0

        for turn in diarization_turns:
            ov = _overlap(seg.start, seg.end, turn.start, turn.end)
            if ov > best_overlap:
                best_overlap = ov
                best_speaker = turn.speaker

        results.append(
            MergedSegment(
                speaker_label=best_speaker,
                start_time_ms=int(seg.start * 1000),
                end_time_ms=int(seg.end * 1000),
                text=seg.text,
                confidence=_logprob_to_confidence(seg.avg_logprob),
            )
        )

    return results
