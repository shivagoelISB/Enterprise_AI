"""Checksum helpers."""

from __future__ import annotations

import hashlib
from pathlib import Path


def sha256_file(path: Path, chunk_size: int = 1024 * 1024) -> str:
    """Return the SHA256 hex digest for a file without loading it into memory."""
    digest = hashlib.sha256()
    with path.open("rb") as file_obj:
        for chunk in iter(lambda: file_obj.read(chunk_size), b""):
            digest.update(chunk)
    return digest.hexdigest()


def checksums_for_files(files: list[Path], root: Path) -> dict[str, str]:
    """Build a relative-path keyed checksum map."""
    return {path.relative_to(root).as_posix(): sha256_file(path) for path in sorted(files)}

