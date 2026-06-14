"""JSON helpers with UTC-safe encoding."""

from __future__ import annotations

from datetime import date, datetime, timezone
from decimal import Decimal
from pathlib import Path
from typing import Any
from uuid import UUID

try:
    import orjson
except ImportError:  # pragma: no cover - production installs orjson from requirements.txt
    orjson = None


def utc_now_iso() -> str:
    """Return the current UTC timestamp in ISO-8601 format."""
    return datetime.now(timezone.utc).isoformat()


def json_default(value: Any) -> Any:
    """Encode common database values that JSON libraries do not handle by default."""
    if isinstance(value, datetime):
        if value.tzinfo is None:
            value = value.replace(tzinfo=timezone.utc)
        return value.astimezone(timezone.utc).isoformat()
    if isinstance(value, date):
        return value.isoformat()
    if isinstance(value, Decimal):
        return str(value)
    if isinstance(value, UUID):
        return str(value)
    if isinstance(value, bytes):
        return value.hex()
    if isinstance(value, Path):
        return str(value)
    raise TypeError(f"Object of type {type(value).__name__} is not JSON serializable")


def dumps(data: Any) -> bytes:
    """Serialize data as pretty JSON bytes."""
    if orjson is None:
        import json

        return json.dumps(data, default=json_default, indent=2, sort_keys=True).encode("utf-8")
    return orjson.dumps(
        data,
        default=json_default,
        option=orjson.OPT_INDENT_2 | orjson.OPT_SORT_KEYS,
    )


def write_json(path: Path, data: Any) -> None:
    """Write JSON atomically enough for export artifacts."""
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(dumps(data) + b"\n")
