"""Parquet streaming helpers."""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pyarrow as pa
import pyarrow.parquet as pq


def iter_parquet_batches(path: Path, batch_size: int) -> Iterator[pa.RecordBatch]:
    """Yield record batches from a Parquet file."""
    parquet_file = pq.ParquetFile(path)
    yield from parquet_file.iter_batches(batch_size=batch_size)


def parquet_schema(path: Path) -> pa.Schema:
    """Return the Arrow schema for a Parquet file."""
    return pq.ParquetFile(path).schema_arrow


def batch_to_records(batch: pa.RecordBatch) -> list[dict[str, Any]]:
    """Convert an Arrow record batch to Python dictionaries."""
    return batch.to_pylist()

