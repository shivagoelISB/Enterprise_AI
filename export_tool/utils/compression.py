"""Streaming compression helpers."""

from __future__ import annotations

import gzip
import shutil
from pathlib import Path

from export_tool.config import CompressionType


def compressed_path(path: Path, compression: CompressionType) -> Path:
    """Return the final compressed path for a source artifact path."""
    if compression == "gzip":
        return path.with_name(f"{path.name}.gz")
    if compression == "zstd":
        return path.with_name(f"{path.name}.zst")
    return path


def compress_file(path: Path, compression: CompressionType) -> Path:
    """Compress a file and remove the uncompressed original."""
    if compression == "none":
        return path
    target = compressed_path(path, compression)
    if compression == "gzip":
        with path.open("rb") as src, gzip.open(target, "wb", compresslevel=6) as dst:
            shutil.copyfileobj(src, dst, length=1024 * 1024)
    elif compression == "zstd":
        try:
            import zstandard as zstd
        except ImportError as exc:
            raise RuntimeError("zstd compression requires the zstandard package") from exc
        compressor = zstd.ZstdCompressor(level=3)
        with path.open("rb") as src, target.open("wb") as dst:
            compressor.copy_stream(src, dst)
    else:
        raise ValueError(f"Unsupported compression type: {compression}")
    path.unlink()
    return target

