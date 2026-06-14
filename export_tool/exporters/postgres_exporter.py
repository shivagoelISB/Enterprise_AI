"""PostgreSQL to Parquet exporter."""

from __future__ import annotations

import logging
from collections.abc import Iterator
from pathlib import Path
from typing import Any

from sqlalchemy import MetaData, Table, create_engine, func, inspect, select
from sqlalchemy.dialects.postgresql import JSON, JSONB
from sqlalchemy.engine import Engine
from tenacity import retry, stop_after_attempt, wait_exponential
from tqdm import tqdm

from export_tool.config import ExportConfig
from export_tool.exporters.base import BaseExporter, safe_export_value
from export_tool.utils.json_utils import dumps
from export_tool.utils.manifest import ExportResult
from export_tool.utils.parquet import StreamingParquetWriter


class PostgresExporter(BaseExporter):
    """Export selected PostgreSQL schemas as one Parquet file per table."""

    system_name = "postgres"

    def __init__(self, config: ExportConfig, logger: logging.Logger) -> None:
        super().__init__(config, logger)
        self.pg_config = config.postgres

    @retry(stop=stop_after_attempt(3), wait=wait_exponential(multiplier=1, min=1, max=10))
    def _engine(self) -> Engine:
        return create_engine(self.pg_config.sqlalchemy_url, pool_pre_ping=True)

    def export(self) -> ExportResult:
        if not self.pg_config.enabled:
            raise RuntimeError("PostgreSQL credentials are incomplete")
        self.output_dir.mkdir(parents=True, exist_ok=True)
        engine = self._engine()
        metadata = MetaData()
        inspector = inspect(engine)
        result = ExportResult(system=self.system_name)

        try:
            for schema in self.pg_config.schemas:
                table_names = inspector.get_table_names(schema=schema)
                for table_name in table_names:
                    qualified = f"{schema}.{table_name}"
                    if not self.selected_any(table_name, qualified):
                        continue
                    table = Table(table_name, metadata, schema=schema, autoload_with=engine)
                    exported_path, row_count, schema_info = self._export_table(
                        engine,
                        table,
                        schema,
                    )
                    result.files.append(exported_path)
                    result.counts[qualified] = row_count
                    result.schemas[qualified] = schema_info
        finally:
            engine.dispose()
        result.statistics["tables_exported"] = len(result.counts)
        return result

    def _export_table(
        self,
        engine: Engine,
        table: Table,
        schema: str,
    ) -> tuple[Path, int, list[dict[str, str]]]:
        output_name = table.name if len(self.pg_config.schemas) == 1 else f"{schema}__{table.name}"
        path = self.output_dir / f"{output_name}.parquet"
        columns = {column.name: column for column in table.columns}
        query = select(table)
        has_incremental_column = self.config.incremental_column in columns
        if self.config.incremental and self.config.since and has_incremental_column:
            query = query.where(columns[self.config.incremental_column] >= self.config.since)
        count_query = select(func.count()).select_from(table)
        if self.config.incremental and self.config.since and has_incremental_column:
            count_query = count_query.where(
                columns[self.config.incremental_column] >= self.config.since
            )
        json_columns = {
            column.name
            for column in table.columns
            if isinstance(column.type, JSON | JSONB)
        }

        with engine.connect().execution_options(stream_results=True) as connection:
            total_rows = int(connection.execute(count_query).scalar_one())
            cursor = connection.execute(query)
            row_iter = self._row_batches(cursor, json_columns)
            with StreamingParquetWriter(path) as writer, tqdm(
                total=total_rows,
                desc=f"postgres:{table.name}",
                unit="rows",
            ) as progress:
                written = 0
                for batch in row_iter:
                    batch_count = writer.write_records(batch)
                    written += batch_count
                    progress.update(batch_count)
                if written == 0:
                    writer.write_empty_columns(columns.keys())

        final_path = self.finalize_artifact(path)
        schema_info = [{"name": column.name, "type": str(column.type)} for column in table.columns]
        self.logger.info("exported postgres table", extra={"table": table.name, "rows": written})
        return final_path, written, schema_info

    def _row_batches(self, cursor: Any, json_columns: set[str]) -> Iterator[list[dict[str, Any]]]:
        mapping_cursor = cursor.mappings()
        while True:
            rows = mapping_cursor.fetchmany(self.config.batch_size)
            if not rows:
                break
            batch: list[dict[str, Any]] = []
            for row in rows:
                record = {}
                for key, value in row.items():
                    cleaned = safe_export_value(value)
                    record[key] = (
                        dumps(cleaned).decode("utf-8")
                        if key in json_columns and cleaned is not None
                        else cleaned
                    )
                batch.append(record)
            yield batch
