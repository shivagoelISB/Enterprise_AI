"""Shared importer primitives."""

from __future__ import annotations

import fnmatch
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from import_tool.config import ImportOptions, ImportSettings


@dataclass
class ImportResult:
    """Result returned by one importer."""

    system: str
    imported_counts: dict[str, int] = field(default_factory=dict)
    skipped_files: list[str] = field(default_factory=list)
    failed_records: list[dict[str, Any]] = field(default_factory=list)
    errors: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    duration_seconds: float = 0.0
    dry_run: bool = False


class BaseImporter:
    """Base class for target importers."""

    system_name: str

    def __init__(
        self,
        settings: ImportSettings,
        options: ImportOptions,
        manifest: dict[str, Any],
    ) -> None:
        self.settings = settings
        self.options = options
        self.manifest = manifest
        self.input_dir = options.input_dir

    def selected(self, *names: str) -> bool:
        """Return whether a table, collection, or index should be imported."""
        includes = self.options.include
        excludes = self.options.exclude
        if includes and not any(
            fnmatch.fnmatch(name, pattern) for pattern in includes for name in names
        ):
            return False
        if excludes and any(
            fnmatch.fnmatch(name, pattern) for pattern in excludes for name in names
        ):
            return False
        return True

    def timed_result(self) -> tuple[ImportResult, float]:
        """Create a result object and capture the start time."""
        return ImportResult(system=self.system_name, dry_run=self.options.dry_run), time.monotonic()

    @staticmethod
    def finish(result: ImportResult, started_at: float) -> ImportResult:
        """Attach elapsed time to a result."""
        result.duration_seconds = round(time.monotonic() - started_at, 3)
        return result

    def manifest_count(self, resource: str) -> int | None:
        """Return expected count for a resource if present."""
        counts = self.manifest.get("row_document_counts", {}).get(self.system_name, {})
        return counts.get(resource)

    def manifest_schema(self, resource: str) -> Any:
        """Return schema metadata for a resource if present."""
        return self.manifest.get("schemas", {}).get(self.system_name, {}).get(resource)

    def system_files(self, suffix: str) -> list[Path]:
        """Return files for this system matching a suffix."""
        system_dir = self.input_dir / self.system_name
        if not system_dir.exists():
            return []
        return sorted(system_dir.glob(f"*{suffix}"))

