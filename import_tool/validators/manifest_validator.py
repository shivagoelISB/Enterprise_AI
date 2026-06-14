"""Manifest validation for exported artifacts."""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from import_tool.utils.json_utils import read_json


@dataclass
class ManifestValidationResult:
    """Result of manifest validation."""

    ok: bool
    manifest: dict[str, Any] = field(default_factory=dict)
    errors: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)


class ManifestValidator:
    """Validate manifest shape and referenced files."""

    REQUIRED_KEYS = {
        "export_timestamp",
        "source_systems_exported",
        "row_document_counts",
        "schemas",
        "files",
    }

    def __init__(self, input_dir: Path) -> None:
        self.input_dir = input_dir
        self.manifest_path = input_dir / "manifest.json"

    def validate(self) -> ManifestValidationResult:
        """Validate manifest.json and file metadata."""
        if not self.manifest_path.exists():
            return ManifestValidationResult(ok=False, errors=["manifest.json is missing"])
        manifest = read_json(self.manifest_path)
        errors: list[str] = []
        warnings: list[str] = []
        missing_keys = sorted(self.REQUIRED_KEYS.difference(manifest))
        if missing_keys:
            errors.append(f"manifest.json missing keys: {', '.join(missing_keys)}")
        systems = manifest.get("source_systems_exported", [])
        counts = manifest.get("row_document_counts", {})
        schemas = manifest.get("schemas", {})
        for system in systems:
            if system not in counts:
                errors.append(f"manifest missing counts for {system}")
            if system not in schemas:
                warnings.append(f"manifest missing schema metadata for {system}")
        for file_entry in manifest.get("files", []):
            relative_path = file_entry.get("path")
            if not relative_path:
                errors.append("manifest contains a file entry without path")
                continue
            path = self.input_dir / relative_path
            if not path.exists():
                errors.append(f"{relative_path} is listed in manifest but is missing")
                continue
            expected_size = file_entry.get("size_bytes")
            if expected_size is not None and path.stat().st_size != expected_size:
                errors.append(f"{relative_path} size mismatch")
            if "sha256" not in file_entry:
                warnings.append(f"{relative_path} missing sha256 in manifest")
        return ManifestValidationResult(
            ok=not errors,
            manifest=manifest,
            errors=errors,
            warnings=warnings,
        )

