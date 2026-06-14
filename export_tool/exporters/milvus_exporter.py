"""Milvus collection exporter."""

from __future__ import annotations

import logging
from collections.abc import Iterator
from pathlib import Path
from typing import Any

from pymilvus import Collection, DataType, connections, utility
from tenacity import retry, stop_after_attempt, wait_exponential
from tqdm import tqdm

from export_tool.config import ExportConfig
from export_tool.exporters.base import BaseExporter, safe_export_value
from export_tool.utils.manifest import ExportResult
from export_tool.utils.parquet import StreamingParquetWriter


class MilvusExporter(BaseExporter):
    """Export Milvus collections to Parquet with vector fields preserved as arrays."""

    system_name = "milvus"

    def __init__(self, config: ExportConfig, logger: logging.Logger) -> None:
        super().__init__(config, logger)
        self.milvus_config = config.milvus

    @retry(stop=stop_after_attempt(3), wait=wait_exponential(multiplier=1, min=1, max=10))
    def _connect(self) -> None:
        kwargs: dict[str, Any] = {
            "alias": self.milvus_config.alias,
            "host": self.milvus_config.host,
            "port": self.milvus_config.port,
        }
        if self.milvus_config.user or self.milvus_config.password:
            kwargs["user"] = self.milvus_config.user
            kwargs["password"] = self.milvus_config.password
        connections.connect(**kwargs)

    def export(self) -> ExportResult:
        self.output_dir.mkdir(parents=True, exist_ok=True)
        self._connect()
        result = ExportResult(system=self.system_name)
        try:
            collections = sorted(utility.list_collections(using=self.milvus_config.alias))
            for collection_name in collections:
                if not self.selected(collection_name):
                    continue
                path, count, schema, vector_dimensions = self._export_collection(collection_name)
                result.files.append(path)
                result.counts[collection_name] = count
                result.schemas[collection_name] = schema
                result.vector_dimensions.update(vector_dimensions)
        finally:
            connections.disconnect(alias=self.milvus_config.alias)
        result.statistics["collections_exported"] = len(result.counts)
        return result

    def _export_collection(
        self, collection_name: str
    ) -> tuple[Path, int, list[dict[str, Any]], dict[str, int]]:
        collection = Collection(collection_name, using=self.milvus_config.alias)
        collection.load()
        fields = collection.schema.fields
        output_fields = [field.name for field in fields]
        primary_field = next((field.name for field in fields if field.is_primary), None)
        vector_dimensions = self._vector_dimensions(collection_name, fields)
        schema = [
            {
                "name": field.name,
                "type": str(field.dtype),
                "is_primary": field.name == primary_field,
                "params": dict(field.params or {}),
            }
            for field in fields
        ]
        path = self.output_dir / f"{collection_name}.parquet"
        total = int(collection.num_entities)

        with StreamingParquetWriter(path) as writer, tqdm(
            total=total,
            desc=f"milvus:{collection_name}",
            unit="entities",
        ) as progress:
            written = 0
            for batch in self._iter_collection(collection, output_fields):
                records = [self._normalize_entity(entity, output_fields) for entity in batch]
                batch_count = writer.write_records(records)
                written += batch_count
                progress.update(batch_count)
            if written == 0:
                writer.write_empty_columns(output_fields)
        collection.release()
        self.logger.info(
            "exported milvus collection",
            extra={"collection": collection_name, "entities": written},
        )
        return self.finalize_artifact(path), written, schema, vector_dimensions

    def _iter_collection(
        self,
        collection: Collection,
        output_fields: list[str],
    ) -> Iterator[list[dict[str, Any]]]:
        if hasattr(collection, "query_iterator"):
            iterator = collection.query_iterator(
                batch_size=self.config.batch_size,
                expr="",
                output_fields=output_fields,
            )
            try:
                while True:
                    batch = iterator.next()
                    if not batch:
                        break
                    yield batch
            finally:
                iterator.close()
            return

        offset = 0
        total = int(collection.num_entities)
        while offset < total:
            yield collection.query(
                expr="",
                output_fields=output_fields,
                limit=self.config.batch_size,
                offset=offset,
            )
            offset += self.config.batch_size

    @staticmethod
    def _normalize_entity(entity: dict[str, Any], output_fields: list[str]) -> dict[str, Any]:
        return {field: safe_export_value(entity.get(field)) for field in output_fields}

    @staticmethod
    def _vector_dimensions(collection_name: str, fields: Any) -> dict[str, int]:
        dimensions: dict[str, int] = {}
        vector_types = {
            dtype
            for dtype in (
                getattr(DataType, "FLOAT_VECTOR", None),
                getattr(DataType, "BINARY_VECTOR", None),
                getattr(DataType, "FLOAT16_VECTOR", None),
                getattr(DataType, "BFLOAT16_VECTOR", None),
                getattr(DataType, "SPARSE_FLOAT_VECTOR", None),
            )
            if dtype is not None
        }
        for field in fields:
            if field.dtype in vector_types and field.params and "dim" in field.params:
                dimensions[f"{collection_name}.{field.name}"] = int(field.params["dim"])
        return dimensions
