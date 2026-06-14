"""Stage 3 — Speaker Diarization via pyannote.audio.

Newer pyannote (≥3.x) returns a DiarizeOutput dataclass, NOT an Annotation
directly. The Annotation is accessed via .speaker_diarization, then
.itertracks(yield_label=True) iterates (segment, _, speaker_label) tuples.

Environment variables
---------------------
PYANNOTE_MODEL         HuggingFace model path (default: pyannote/speaker-diarization-3.1)
PYANNOTE_HF_TOKEN      HuggingFace token for gated models (required for pyannote)
PYANNOTE_DEVICE        torch device (default: cuda)
"""

import logging
import os
from dataclasses import dataclass
from pathlib import Path
from typing import List

logger = logging.getLogger(__name__)

PYANNOTE_MODEL  = os.getenv("PYANNOTE_MODEL",  "pyannote/speaker-diarization-3.1")
PYANNOTE_DEVICE = os.getenv("PYANNOTE_DEVICE", "cuda")
HF_TOKEN        = os.getenv("PYANNOTE_HF_TOKEN") or os.getenv("HF_TOKEN")

_pipeline = None


def _get_pipeline():
    global _pipeline
    if _pipeline is None:
        import torch
        from pyannote.audio import Pipeline  # type: ignore

        logger.info("Loading diarization pipeline '%s'...", PYANNOTE_MODEL)

        from pyannote.audio.core import model as _pyannote_model  # type: ignore

        # Patch 1 — PyTorch 2.6 changed torch.load default to weights_only=True.
        # Pyannote checkpoints contain multiple custom globals that require an
        # ever-growing allowlist. Force weights_only=False for pipeline loading only.
        _original_torch_load = torch.load
        torch.load = lambda *a, **kw: _original_torch_load(*a, **{**kw, "weights_only": False})

        # Patch 2 — Sub-models referenced in config.yaml (segmentation, embedding)
        # are passed as absolute path strings to Model.from_pretrained(), which
        # internally calls hf_hub_download() and rejects non-HF-repo-ID strings.
        # Convert absolute path strings to Path objects so pyannote loads them locally.
        _original_model_from_pretrained = _pyannote_model.Model.from_pretrained.__func__

        @classmethod  # type: ignore[misc]
        def _patched_model_from_pretrained(cls, checkpoint, *args, **kwargs):
            if isinstance(checkpoint, str) and Path(checkpoint).is_absolute():
                checkpoint = Path(checkpoint)
            return _original_model_from_pretrained(cls, checkpoint, *args, **kwargs)

        _pyannote_model.Model.from_pretrained = _patched_model_from_pretrained
        try:
            # Pass Path to config.yaml for local models; HF repo ID string for remote.
            local_config = Path(PYANNOTE_MODEL) / "config.yaml"
            model_ref = local_config if local_config.exists() else PYANNOTE_MODEL
            kwargs = {"use_auth_token": HF_TOKEN} if HF_TOKEN else {}
            _pipeline = Pipeline.from_pretrained(model_ref, **kwargs)
        finally:
            torch.load = _original_torch_load
            _pyannote_model.Model.from_pretrained = classmethod(_original_model_from_pretrained)

        device = PYANNOTE_DEVICE
        if device == "cuda" and not torch.cuda.is_available():
            logger.warning("CUDA requested but not available — falling back to CPU")
            device = "cpu"
        _pipeline.to(torch.device(device))
        logger.info("Diarization pipeline loaded on %s.", device)
    return _pipeline


@dataclass
class DiarizationTurn:
    start: float          # seconds
    end: float            # seconds
    speaker: str          # SPEAKER_00, SPEAKER_01, …


def diarize(wav_path: Path) -> List[DiarizationTurn]:
    """Run speaker diarization on a WAV file.

    Handles both the legacy Annotation return type and the newer DiarizeOutput
    dataclass from pyannote ≥3.x.

    Args:
        wav_path: Path to 16kHz mono WAV.

    Returns:
        List of DiarizationTurn, sorted by start time.
    """
    pipeline = _get_pipeline()

    logger.info("Running speaker diarization on %s...", wav_path)
    output = pipeline(str(wav_path))

    # pyannote ≥3.x wraps result in DiarizeOutput; earlier versions return Annotation directly.
    annotation = getattr(output, "speaker_diarization", output)

    turns = []
    for segment, _, speaker in annotation.itertracks(yield_label=True):
        turns.append(
            DiarizationTurn(
                start=segment.start,
                end=segment.end,
                speaker=speaker,
            )
        )

    turns.sort(key=lambda t: t.start)
    logger.info("Diarization complete: %d turns, %d unique speakers", len(turns), len({t.speaker for t in turns}))
    return turns
