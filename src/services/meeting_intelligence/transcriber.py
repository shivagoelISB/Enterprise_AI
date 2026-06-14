"""Stage 2 — Transcription via faster-whisper.

Environment variables
---------------------
WHISPER_MODEL       Model name          (default: whisper-large-v3)
WHISPER_DEVICE      Device              (default: cuda)
WHISPER_COMPUTE     Compute type        (default: float16)
WHISPER_BEAM_SIZE   Beam search width   (default: 5)
WHISPER_LANGUAGE    Language code       (default: en)
"""

import logging
import os
from dataclasses import dataclass
from pathlib import Path
from typing import List, Optional

logger = logging.getLogger(__name__)

WHISPER_MODEL    = os.getenv("WHISPER_MODEL",    "whisper-large-v3")
WHISPER_DEVICE   = os.getenv("WHISPER_DEVICE",   "cuda")
WHISPER_COMPUTE  = os.getenv("WHISPER_COMPUTE",  "float16")
WHISPER_BEAM     = int(os.getenv("WHISPER_BEAM_SIZE", "5"))
WHISPER_LANGUAGE = os.getenv("WHISPER_LANGUAGE", "en")

# Segments above this probability are likely non-speech hallucinations
NO_SPEECH_THRESHOLD = 0.8

_model = None


def _get_model():
    global _model
    if _model is None:
        from faster_whisper import WhisperModel  # type: ignore
        logger.info("Loading Whisper model '%s' on %s/%s...", WHISPER_MODEL, WHISPER_DEVICE, WHISPER_COMPUTE)
        _model = WhisperModel(WHISPER_MODEL, device=WHISPER_DEVICE, compute_type=WHISPER_COMPUTE)
        logger.info("Whisper model loaded.")
    return _model


@dataclass
class WhisperSegment:
    start: float        # seconds
    end: float          # seconds
    text: str
    avg_logprob: float
    no_speech_prob: float


def transcribe(wav_path: Path, language: Optional[str] = None) -> List[WhisperSegment]:
    """Transcribe a WAV file and return filtered segments.

    Segments with no_speech_prob > NO_SPEECH_THRESHOLD are dropped.
    word_timestamps are enabled for precise alignment with diarization.

    Args:
        wav_path: Path to 16kHz mono WAV.
        language: Override WHISPER_LANGUAGE env var if provided.

    Returns:
        List of WhisperSegment (non-hallucination segments only).
    """
    model = _get_model()
    lang = (language or WHISPER_LANGUAGE).strip() or None

    logger.info("Transcribing %s (language=%s)...", wav_path, lang)
    segments_iter, info = model.transcribe(
        str(wav_path),
        language=lang,
        beam_size=WHISPER_BEAM,
        vad_filter=True,
        vad_parameters={"min_silence_duration_ms": 500},
        word_timestamps=True,
    )

    logger.info("Detected language: %s (prob=%.2f)", info.language, info.language_probability)

    results = []
    skipped = 0
    for seg in segments_iter:
        if seg.no_speech_prob > NO_SPEECH_THRESHOLD:
            skipped += 1
            continue
        results.append(
            WhisperSegment(
                start=seg.start,
                end=seg.end,
                text=seg.text.strip(),
                avg_logprob=seg.avg_logprob,
                no_speech_prob=seg.no_speech_prob,
            )
        )

    logger.info(
        "Transcription complete: %d segments kept, %d hallucinations skipped",
        len(results), skipped,
    )
    return results
