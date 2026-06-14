"""Shared exporter helpers."""

from __future__ import annotations

import fnmatch
import logging
from pathlib import Path
from typing import Any

from export_tool.config import ExportConfig
from export_tool.utils.compression import compress_file
from export_tool.utils.json_utils import json_default


class BaseExporter:
    """Base class for filesystem exporters."""

    system_name: str

    def __init__(self, config: ExportConfig, logger: logging.Logger) -> None:
        self.config = config
        self.logger = logger
        self.output_dir = config.output_dir / self.system_name

    def selected(self, name: str) -> bool:
        """Return whether a table, index, or collection should be exported."""
        return self.selected_any(name)

    def selected_any(self, *names: str) -> bool:
        """Return whether any resource alias is included and no alias is excluded."""
        includes = self.config.include
        excludes = self.config.exclude
        if includes and not any(
            fnmatch.fnmatch(name, pattern) for pattern in includes for name in names
        ):
            return False
        if excludes and any(
            fnmatch.fnmatch(name, pattern) for pattern in excludes for name in names
        ):
            return False
        return True

    def finalize_artifact(self, path: Path) -> Path:
        """Apply requested compression to an artifact."""
        return compress_file(path, self.config.compression)


def safe_export_value(value: Any) -> Any:
    """Return a portable scalar/list/dict value for CSV, JSON, and Parquet writers."""
    if value is None or isinstance(value, str | int | float | bool):
        return value
    if isinstance(value, list):
        return [safe_export_value(item) for item in value]
    if isinstance(value, tuple | set):
        return [safe_export_value(item) for item in value]
    if isinstance(value, dict):
        return {str(key): safe_export_value(val) for key, val in value.items()}
    try:
        return json_default(value)
    except TypeError:
        return str(value)
