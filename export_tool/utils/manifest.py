"""Manifest data structures and writer."""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any

from export_tool.utils.hashing import checksums_for_files
from export_tool.utils.json_utils import utc_now_iso, write_json


@dataclass
class ExportedFile:
    """Metadata about one exported artifact."""

    path: str
    size_bytes: int
    sha256: str


@dataclass
class ExportResult:
    """Result returned by an exporter."""

    system: str
    counts: dict[str, int] = field(default_factory=dict)
    schemas: dict[str, Any] = field(default_factory=dict)
    vector_dimensions: dict[str, int] = field(default_factory=dict)
    files: list[Path] = field(default_factory=list)
    statistics: dict[str, Any] = field(default_factory=dict)


def write_manifest(
    output_dir: Path,
    platform_version: str,
    results: list[ExportResult],
    extra: dict[str, Any] | None = None,
) -> tuple[Path, Path]:
    """Generate manifest.json and checksums.json for all exported files."""
    exported_files = [path for result in results for path in result.files]
    checksum_map = checksums_for_files(exported_files, output_dir)
    file_entries = [
        asdict(
            ExportedFile(
                path=path.relative_to(output_dir).as_posix(),
                size_bytes=path.stat().st_size,
                sha256=checksum_map[path.relative_to(output_dir).as_posix()],
            )
        )
        for path in sorted(exported_files)
    ]
    manifest = {
        "export_timestamp": utc_now_iso(),
        "platform_version": platform_version,
        "source_systems_exported": [result.system for result in results],
        "row_document_counts": {result.system: result.counts for result in results},
        "schemas": {result.system: result.schemas for result in results},
        "vector_dimensions": {
            result.system: result.vector_dimensions
            for result in results
            if result.vector_dimensions
        },
        "files": file_entries,
        "statistics": {result.system: result.statistics for result in results},
        "options": extra or {},
    }
    manifest_path = output_dir / "manifest.json"
    checksums_path = output_dir / "checksums.json"
    write_json(manifest_path, manifest)
    write_json(checksums_path, checksum_map)
    return manifest_path, checksums_path

