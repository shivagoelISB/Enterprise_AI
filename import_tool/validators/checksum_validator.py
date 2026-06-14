"""Checksum validation for exported artifacts."""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path

from import_tool.utils.hashing import sha256_file
from import_tool.utils.json_utils import read_json


@dataclass
class ChecksumValidationResult:
    """Result of checksum validation."""

    ok: bool
    checked_files: int = 0
    errors: list[str] = field(default_factory=list)


class ChecksumValidator:
    """Validate checksums.json against files on disk."""

    def __init__(self, input_dir: Path) -> None:
        self.input_dir = input_dir
        self.checksums_path = input_dir / "checksums.json"

    def validate(self) -> ChecksumValidationResult:
        """Validate all checksum entries."""
        if not self.checksums_path.exists():
            return ChecksumValidationResult(ok=False, errors=["checksums.json is missing"])
        checksums = read_json(self.checksums_path)
        errors: list[str] = []
        checked = 0
        for relative_path, expected_hash in sorted(checksums.items()):
            path = self.input_dir / relative_path
            if not path.exists():
                errors.append(f"{relative_path} is listed in checksums.json but is missing")
                continue
            actual_hash = sha256_file(path)
            checked += 1
            if actual_hash != expected_hash:
                errors.append(f"{relative_path} checksum mismatch")
        return ChecksumValidationResult(ok=not errors, checked_files=checked, errors=errors)

