"""Parquet writer helpers."""

from __future__ import annotations

from collections.abc import Iterable
from pathlib import Path
from typing import Any

import pyarrow as pa
import pyarrow.parquet as pq


class StreamingParquetWriter:
    """Append record batches to one Parquet file while keeping memory bounded."""

    def __init__(self, path: Path) -> None:
        self.path = path
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._writer: pq.ParquetWriter | None = None

    def write_records(self, records: Iterable[dict[str, Any]]) -> int:
        """Write records and return how many were written."""
        rows = list(records)
        if not rows:
            return 0
        table = pa.Table.from_pylist(rows)
        if self._writer is None:
            self._writer = pq.ParquetWriter(self.path, table.schema, compression="snappy")
        elif not table.schema.equals(self._writer.schema, check_metadata=False):
            table = table.cast(self._writer.schema)
        self._writer.write_table(table)
        return len(rows)

    def write_empty_columns(self, columns: Iterable[str]) -> None:
        """Write a valid empty Parquet file with the requested columns."""
        table = pa.Table.from_pydict({column: [] for column in columns})
        pq.write_table(table, self.path, compression="snappy")

    def close(self) -> None:
        """Close the underlying Parquet writer."""
        if self._writer is not None:
            self._writer.close()
            self._writer = None

    def __enter__(self) -> "StreamingParquetWriter":
        return self

    def __exit__(self, *_: object) -> None:
        self.close()
