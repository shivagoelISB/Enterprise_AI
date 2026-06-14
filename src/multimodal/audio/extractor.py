"""Stage 1 — Audio Extraction.

Downloads a video/audio file from MinIO and extracts a 16kHz mono WAV
using FFmpeg. The output WAV is a temporary file in /tmp that the caller
is responsible for cleaning up.

Environment variables
---------------------
MINIO_ENDPOINT      MinIO host:port  (default: localhost:9000)
MINIO_ACCESS_KEY    MinIO access key (default: admin)
MINIO_SECRET_KEY    MinIO secret key (default: devpassword)
MINIO_SECURE        Use HTTPS        (default: false)
"""

import logging
import os
import subprocess
import tempfile
from pathlib import Path

logger = logging.getLogger(__name__)

MINIO_ENDPOINT   = os.getenv("MINIO_ENDPOINT",   "localhost:9000")
MINIO_ACCESS_KEY = os.getenv("MINIO_ROOT_USER",     "admin")
MINIO_SECRET_KEY = os.getenv("MINIO_ROOT_PASSWORD", "devpassword123")
MINIO_SECURE     = os.getenv("MINIO_SECURE", "false").lower() == "true"


def _get_minio_client():
    from minio import Minio  # type: ignore
    return Minio(
        MINIO_ENDPOINT,
        access_key=MINIO_ACCESS_KEY,
        secret_key=MINIO_SECRET_KEY,
        secure=MINIO_SECURE,
    )


def _validate_minio_key(minio_key: str) -> None:
    """Reject keys that attempt directory traversal or absolute path injection."""
    # Normalize and check for traversal components
    p = Path(minio_key)
    if p.is_absolute():
        raise ValueError(f"minio_key must be a relative path, got: {minio_key!r}")
    if ".." in p.parts:
        raise ValueError(f"minio_key must not contain '..', got: {minio_key!r}")
    # Only allow safe characters in the key (alphanumeric, hyphens, underscores, dots, forward slashes)
    import re
    if not re.fullmatch(r"[\w\-./]+", minio_key):
        raise ValueError(f"minio_key contains invalid characters: {minio_key!r}")


def download_from_minio(bucket: str, minio_key: str) -> Path:
    """Download a MinIO object to a temp file and return its path."""
    _validate_minio_key(minio_key)
    client = _get_minio_client()
    suffix = Path(minio_key).suffix or ".mp4"
    tmp = tempfile.NamedTemporaryFile(delete=False, suffix=suffix)
    tmp.close()
    client.fget_object(bucket, minio_key, tmp.name)
    logger.info("Downloaded %s/%s → %s (%d bytes)", bucket, minio_key, tmp.name, Path(tmp.name).stat().st_size)
    return Path(tmp.name)


def extract_audio(input_path: Path) -> Path:
    """Extract a 16kHz mono WAV from any audio/video file using FFmpeg.

    Returns the path to the temporary WAV file.
    The caller must delete it after use.
    """
    wav_tmp = tempfile.NamedTemporaryFile(delete=False, suffix=".wav")
    wav_tmp.close()
    output_path = Path(wav_tmp.name)

    cmd = [
        "ffmpeg", "-y",
        "-i", str(input_path),
        "-vn",                    # drop video stream
        "-acodec", "pcm_s16le",   # 16-bit PCM
        "-ar", "16000",           # 16 kHz sample rate
        "-ac", "1",               # mono
        str(output_path),
    ]

    logger.info("FFmpeg extracting audio: %s → %s", input_path, output_path)
    result = subprocess.run(cmd, capture_output=True, text=True)

    if result.returncode != 0:
        raise RuntimeError(
            f"FFmpeg failed (exit {result.returncode}): {result.stderr[-500:]}"
        )

    logger.info("Audio extracted: %s (%.1f MB)", output_path, output_path.stat().st_size / 1_048_576)
    return output_path


def download_and_extract(bucket: str, minio_key: str) -> tuple[Path, Path]:
    """Convenience wrapper: download from MinIO then extract audio.

    Returns (source_path, wav_path). Both are temp files; caller cleans up.
    """
    source = download_from_minio(bucket, minio_key)
    wav = extract_audio(source)
    return source, wav
