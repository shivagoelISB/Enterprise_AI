"""Structured UTC logging setup."""

from __future__ import annotations

import logging
import time


class ContextDefaultsFilter(logging.Filter):
    """Ensure structured fields exist for every log record."""

    def filter(self, record: logging.LogRecord) -> bool:
        if not hasattr(record, "system"):
            record.system = "-"
        if not hasattr(record, "resource"):
            record.resource = "-"
        return True


def _utc_converter(*_: object) -> time.struct_time:
    return time.gmtime()


def configure_logging(level: str) -> logging.Logger:
    """Configure structured-enough UTC logs for CLI operation."""
    logging.Formatter.converter = _utc_converter
    logging.basicConfig(
        level=getattr(logging, level),
        format=(
            "%(asctime)sZ %(levelname)s %(name)s "
            "event=%(message)s system=%(system)s resource=%(resource)s"
        ),
        datefmt="%Y-%m-%dT%H:%M:%S",
    )
    defaults_filter = ContextDefaultsFilter()
    logging.getLogger().addFilter(defaults_filter)
    for handler in logging.getLogger().handlers:
        handler.addFilter(defaults_filter)
    return logging.getLogger("import_tool")
