"""JSON helpers for import metadata and reports."""

from __future__ import annotations

import json
from datetime import date, datetime, timezone
from decimal import Decimal
from pathlib import Path
from typing import Any
from uuid import UUID

try:
    import orjson
except ImportError:  # pragma: no cover - requirements install orjson in production
    orjson = None


def utc_now_iso() -> str:
    """Return the current UTC timestamp in ISO-8601 format."""
    return datetime.now(timezone.utc).isoformat()


def json_default(value: Any) -> Any:
    """Encode common import values that JSON libraries do not handle."""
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
        return json.dumps(data, default=json_default, indent=2, sort_keys=True).encode("utf-8")
    return orjson.dumps(
        data,
        default=json_default,
        option=orjson.OPT_INDENT_2 | orjson.OPT_SORT_KEYS,
    )


def loads_bytes(data: bytes) -> Any:
    """Deserialize JSON bytes."""
    if orjson is None:
        return json.loads(data.decode("utf-8"))
    return orjson.loads(data)


def read_json(path: Path) -> Any:
    """Read a JSON file."""
    return loads_bytes(path.read_bytes())


def write_json(path: Path, data: Any) -> None:
    """Write JSON to disk."""
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(dumps(data) + b"\n")

