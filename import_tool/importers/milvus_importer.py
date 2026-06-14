"""Milvus Parquet importer."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pyarrow as pa
from pymilvus import Collection, CollectionSchema, DataType, FieldSchema, connections, utility
from tenacity import retry, stop_after_attempt, wait_exponential

from import_tool.importers.base import BaseImporter, ImportResult
from import_tool.utils.parquet import batch_to_records, iter_parquet_batches, parquet_schema


class MilvusImporter(BaseImporter):
    """Import Parquet files into Milvus collections."""

    system_name = "milvus"

    @retry(stop=stop_after_attempt(3), wait=wait_exponential(multiplier=1, min=1, max=10))
    def _connect(self) -> None:
        kwargs: dict[str, Any] = {
            "alias": "import_tool",
            "host": self.settings.milvus_host,
            "port": self.settings.milvus_port,
        }
        if self.settings.milvus_user or self.settings.milvus_password:
            kwargs["user"] = self.settings.milvus_user
            kwargs["password"] = self.settings.milvus_password
        if self.settings.milvus_db_name:
            kwargs["db_name"] = self.settings.milvus_db_name
        connections.connect(**kwargs)

    def import_data(self) -> ImportResult:
        result, started_at = self.timed_result()
        self._connect()
        try:
            for path in self.system_files(".parquet"):
                collection_name = path.stem
                if not self.selected(collection_name):
                    result.skipped_files.append(path.as_posix())
                    continue
                if self.options.dry_run:
                    self._validate_schema(collection_name, path)
                    result.imported_counts[collection_name] = self._count_rows(path)
                    continue
                collection = self._ensure_collection(collection_name, path)
                if self.options.truncate_existing and utility.has_collection(
                    collection_name,
                    using="import_tool",
                ):
                    utility.drop_collection(collection_name, using="import_tool")
                    collection = self._ensure_collection(collection_name, path)
                imported = self._insert_parquet(collection, collection_name, path, result)
                collection.flush()
                self._ensure_vector_indexes(collection, collection_name)
                result.imported_counts[collection_name] = imported
        except Exception as exc:
            result.errors.append(str(exc))
            if not self.options.continue_on_error:
                raise
        finally:
            connections.disconnect(alias="import_tool")
        return self.finish(result, started_at)

    def _ensure_collection(self, collection_name: str, path: Path) -> Collection:
        if utility.has_collection(collection_name, using="import_tool"):
            return Collection(collection_name, using="import_tool")
        schema = self._collection_schema(collection_name, path)
        return Collection(collection_name, schema=schema, using="import_tool")

    def _collection_schema(self, collection_name: str, path: Path) -> CollectionSchema:
        arrow_schema = parquet_schema(path)
        manifest_schema = self.manifest_schema(collection_name) or []
        vector_dimensions = self._vector_dimensions(collection_name)
        primary_field = self._primary_field(manifest_schema, arrow_schema)
        fields: list[FieldSchema] = []
        for field in arrow_schema:
            vector_dim = vector_dimensions.get(field.name)
            if vector_dim is not None:
                fields.append(
                    FieldSchema(
                        name=field.name,
                        dtype=DataType.FLOAT_VECTOR,
                        dim=vector_dim,
                    )
                )
                continue
            dtype, kwargs = self._scalar_type(field)
            fields.append(
                FieldSchema(
                    name=field.name,
                    dtype=dtype,
                    is_primary=field.name == primary_field,
                    auto_id=False,
                    **kwargs,
                )
            )
        return CollectionSchema(
            fields=fields,
            description=f"Imported from Enterprise AI export: {collection_name}",
            enable_dynamic_field=False,
        )

    def _insert_parquet(
        self,
        collection: Collection,
        collection_name: str,
        path: Path,
        result: ImportResult,
    ) -> int:
        fields = [field.name for field in collection.schema.fields]
        vector_dimensions = self._vector_dimensions(collection_name)
        imported = 0
        for batch in iter_parquet_batches(path, self.options.batch_size):
            records = batch_to_records(batch)
            self._validate_vectors(records, vector_dimensions)
            columns = [[record.get(field) for record in records] for field in fields]
            try:
                if hasattr(collection, "upsert") and not self.options.truncate_existing:
                    collection.upsert(columns)
                else:
                    collection.insert(columns)
                imported += len(records)
            except Exception as exc:
                result.failed_records.append(
                    {"resource": collection_name, "count": len(records), "error": str(exc)}
                )
                if not self.options.continue_on_error:
                    raise
        return imported

    def _validate_schema(self, collection_name: str, path: Path) -> None:
        arrow_schema = parquet_schema(path)
        field_names = set(arrow_schema.names)
        for vector_field in self._vector_dimensions(collection_name):
            if vector_field not in field_names:
                raise ValueError(f"{collection_name}.{vector_field} missing from Parquet schema")

    def _validate_vectors(
        self,
        records: list[dict[str, Any]],
        vector_dimensions: dict[str, int],
    ) -> None:
        for field_name, expected_dim in vector_dimensions.items():
            for index, record in enumerate(records):
                vector = record.get(field_name)
                if vector is None:
                    raise ValueError(f"{field_name} vector is null at batch row {index}")
                if len(vector) != expected_dim:
                    raise ValueError(
                        f"{field_name} expected dimension {expected_dim}, got {len(vector)}"
                    )

    def _vector_dimensions(self, collection_name: str) -> dict[str, int]:
        raw_dimensions = self.manifest.get("vector_dimensions", {}).get("milvus", {})
        dimensions: dict[str, int] = {}
        for key, value in raw_dimensions.items():
            prefix = f"{collection_name}."
            if key.startswith(prefix):
                dimensions[key.removeprefix(prefix)] = int(value)
        return dimensions

    @staticmethod
    def _primary_field(manifest_schema: Any, arrow_schema: pa.Schema) -> str:
        if isinstance(manifest_schema, list):
            for field in manifest_schema:
                if field.get("is_primary"):
                    return str(field["name"])
        for candidate in ("id", "pk", "primary_key"):
            if candidate in arrow_schema.names:
                return candidate
        return arrow_schema.names[0]

    @staticmethod
    def _scalar_type(field: pa.Field) -> tuple[Any, dict[str, Any]]:
        dtype = field.type
        if pa.types.is_boolean(dtype):
            return DataType.BOOL, {}
        if pa.types.is_integer(dtype):
            return DataType.INT64, {}
        if pa.types.is_floating(dtype):
            return DataType.DOUBLE, {}
        if pa.types.is_struct(dtype) or pa.types.is_map(dtype):
            return DataType.JSON, {}
        if pa.types.is_list(dtype):
            return DataType.JSON, {}
        return DataType.VARCHAR, {"max_length": 65535}

    def _ensure_vector_indexes(self, collection: Collection, collection_name: str) -> None:
        vector_dimensions = self._vector_dimensions(collection_name)
        if not vector_dimensions:
            return
        for field_name in vector_dimensions:
            index_params = {
                "index_type": self.settings.milvus_index_type,
                "metric_type": self.settings.milvus_metric_type,
                "params": self._index_params(),
            }
            try:
                collection.create_index(field_name=field_name, index_params=index_params)
            except Exception:
                if not self.options.continue_on_error:
                    raise

    def _index_params(self) -> dict[str, Any]:
        index_type = self.settings.milvus_index_type.upper()
        if index_type == "IVF_FLAT":
            return {"nlist": 1024}
        if index_type == "HNSW":
            return {"M": 16, "efConstruction": 200}
        return {}

    @staticmethod
    def _count_rows(path: Path) -> int:
        return sum(batch.num_rows for batch in iter_parquet_batches(path, 100_000))

