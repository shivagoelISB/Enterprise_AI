"""PostgreSQL Parquet importer."""

from __future__ import annotations

import csv
import io
from decimal import Decimal
from pathlib import Path
from typing import Any

import pyarrow as pa
from sqlalchemy import create_engine, inspect, text
from sqlalchemy.engine import Engine
from tenacity import retry, stop_after_attempt, wait_exponential

from import_tool.importers.base import BaseImporter, ImportResult
from import_tool.utils.json_utils import dumps
from import_tool.utils.parquet import iter_parquet_batches, parquet_schema


class PostgresImporter(BaseImporter):
    """Import Parquet files into PostgreSQL tables."""

    system_name = "postgres"

    @retry(stop=stop_after_attempt(3), wait=wait_exponential(multiplier=1, min=1, max=10))
    def _engine(self) -> Engine:
        return create_engine(self.settings.postgres_url, pool_pre_ping=True)

    def import_data(self) -> ImportResult:
        result, started_at = self.timed_result()
        engine = self._engine()
        try:
            schema = self.options.postgres_schema
            self._ensure_schema(engine, schema)
            files = self._ordered_files()
            for path in files:
                table_name = self._table_name(path)
                qualified = f"{schema}.{table_name}"
                if not self.selected(table_name, qualified):
                    result.skipped_files.append(path.as_posix())
                    continue
                if self.options.dry_run:
                    row_count = self._count_parquet_rows(path)
                    result.imported_counts[qualified] = row_count
                    continue
                self._ensure_table(engine, schema, table_name, path, qualified)
                if self.options.truncate_existing:
                    self._truncate_table(engine, schema, table_name)
                imported = self._copy_parquet(engine, schema, table_name, path)
                result.imported_counts[qualified] = imported
        except Exception as exc:
            result.errors.append(str(exc))
            if not self.options.continue_on_error:
                raise
        finally:
            engine.dispose()
        return self.finish(result, started_at)

    def _ordered_files(self) -> list[Path]:
        files = self.system_files(".parquet")
        dependency_order = self.manifest.get("dependencies", {}).get("postgres", [])
        if not dependency_order:
            return sorted(files, key=lambda path: (self._looks_like_reference(path), path.name))
        rank = {name: index for index, name in enumerate(dependency_order)}
        return sorted(files, key=lambda path: (rank.get(self._table_name(path), 10_000), path.name))

    @staticmethod
    def _looks_like_reference(path: Path) -> int:
        name = path.stem.lower()
        return 0 if name.startswith(("ref_", "lookup_", "dim_")) or name.endswith("_types") else 1

    @staticmethod
    def _table_name(path: Path) -> str:
        return path.stem.split("__", maxsplit=1)[-1]

    @staticmethod
    def _quote(identifier: str) -> str:
        return '"' + identifier.replace('"', '""') + '"'

    def _ensure_schema(self, engine: Engine, schema: str) -> None:
        with engine.begin() as connection:
            connection.execute(text(f"CREATE SCHEMA IF NOT EXISTS {self._quote(schema)}"))

    def _ensure_table(
        self,
        engine: Engine,
        schema: str,
        table_name: str,
        path: Path,
        qualified: str,
    ) -> None:
        inspector = inspect(engine)
        if inspector.has_table(table_name, schema=schema):
            return
        arrow_schema = parquet_schema(path)
        manifest_schema = self.manifest_schema(qualified) or self.manifest_schema(table_name)
        column_defs = []
        for field in arrow_schema:
            pg_type = self._postgres_type(field, manifest_schema)
            column_defs.append(f"{self._quote(field.name)} {pg_type}")
        ddl = (
            f"CREATE TABLE IF NOT EXISTS {self._quote(schema)}.{self._quote(table_name)} "
            f"({', '.join(column_defs)})"
        )
        with engine.begin() as connection:
            connection.execute(text(ddl))

    def _postgres_type(self, field: pa.Field, manifest_schema: Any) -> str:
        manifest_type = self._manifest_type(field.name, manifest_schema).upper()
        if "JSON" in manifest_type:
            return "JSONB"
        if "TIMESTAMP" in manifest_type:
            return "TIMESTAMPTZ"
        if "DATE" in manifest_type:
            return "DATE"
        if "NUMERIC" in manifest_type or "DECIMAL" in manifest_type:
            return "NUMERIC"
        dtype = field.type
        if pa.types.is_boolean(dtype):
            return "BOOLEAN"
        if pa.types.is_integer(dtype):
            return "BIGINT"
        if pa.types.is_floating(dtype):
            return "DOUBLE PRECISION"
        if pa.types.is_decimal(dtype):
            return "NUMERIC"
        if pa.types.is_timestamp(dtype):
            return "TIMESTAMPTZ"
        if pa.types.is_date(dtype):
            return "DATE"
        if pa.types.is_struct(dtype) or pa.types.is_list(dtype) or pa.types.is_map(dtype):
            return "JSONB"
        return "TEXT"

    @staticmethod
    def _manifest_type(column_name: str, manifest_schema: Any) -> str:
        if not isinstance(manifest_schema, list):
            return ""
        for column in manifest_schema:
            if column.get("name") == column_name:
                return str(column.get("type", ""))
        return ""

    def _truncate_table(self, engine: Engine, schema: str, table_name: str) -> None:
        with engine.begin() as connection:
            connection.execute(
                text(
                    f"TRUNCATE TABLE {self._quote(schema)}.{self._quote(table_name)} "
                    "RESTART IDENTITY CASCADE"
                )
            )

    def _copy_parquet(self, engine: Engine, schema: str, table_name: str, path: Path) -> int:
        raw_connection = engine.raw_connection()
        imported = 0
        try:
            cursor = raw_connection.cursor()
            for batch in iter_parquet_batches(path, self.options.batch_size):
                columns = batch.schema.names
                buffer = self._records_to_csv(batch.to_pylist(), columns)
                column_sql = ", ".join(self._quote(column) for column in columns)
                copy_sql = (
                    f"COPY {self._quote(schema)}.{self._quote(table_name)} ({column_sql}) "
                    "FROM STDIN WITH (FORMAT CSV, NULL '\\N')"
                )
                cursor.copy_expert(copy_sql, buffer)
                imported += batch.num_rows
            raw_connection.commit()
        except Exception:
            raw_connection.rollback()
            raise
        finally:
            raw_connection.close()
        return imported

    @staticmethod
    def _records_to_csv(records: list[dict[str, Any]], columns: list[str]) -> io.StringIO:
        buffer = io.StringIO()
        writer = csv.writer(buffer, lineterminator="\n")
        for record in records:
            writer.writerow(
                [PostgresImporter._copy_value(record.get(column)) for column in columns]
            )
        buffer.seek(0)
        return buffer

    @staticmethod
    def _copy_value(value: Any) -> Any:
        if value is None:
            return r"\N"
        if isinstance(value, dict | list):
            return dumps(value).decode("utf-8")
        if isinstance(value, Decimal):
            return str(value)
        return value

    @staticmethod
    def _count_parquet_rows(path: Path) -> int:
        return sum(batch.num_rows for batch in iter_parquet_batches(path, 100_000))
