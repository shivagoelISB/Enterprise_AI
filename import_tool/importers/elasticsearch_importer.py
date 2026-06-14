"""Elasticsearch NDJSON bulk importer."""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path
from typing import Any

from elasticsearch import Elasticsearch, helpers
from tenacity import retry, stop_after_attempt, wait_exponential

from import_tool.importers.base import BaseImporter, ImportResult
from import_tool.utils.json_utils import loads_bytes


class ElasticsearchImporter(BaseImporter):
    """Import Elasticsearch bulk NDJSON artifacts."""

    system_name = "elasticsearch"

    @retry(stop=stop_after_attempt(3), wait=wait_exponential(multiplier=1, min=1, max=10))
    def _client(self) -> Elasticsearch:
        basic_auth = (
            (self.settings.elasticsearch_user, self.settings.elasticsearch_password)
            if self.settings.elasticsearch_user or self.settings.elasticsearch_password
            else None
        )
        return Elasticsearch(
            self.settings.elasticsearch_host,
            basic_auth=basic_auth,
            request_timeout=self.settings.elasticsearch_timeout_seconds,
            retry_on_timeout=True,
            max_retries=3,
        )

    def import_data(self) -> ImportResult:
        result, started_at = self.timed_result()
        client = self._client()
        try:
            for path in self.system_files(".ndjson"):
                source_index = path.stem
                target_index = f"{self.options.es_index_prefix}{source_index}"
                if not self.selected(source_index, target_index):
                    result.skipped_files.append(path.as_posix())
                    continue
                if self.options.dry_run:
                    result.imported_counts[target_index] = self._count_bulk_docs(path)
                    continue
                self._ensure_index(client, source_index, target_index)
                imported = self._bulk_import(client, path, target_index, result)
                result.imported_counts[target_index] = imported
        except Exception as exc:
            result.errors.append(str(exc))
            if not self.options.continue_on_error:
                raise
        finally:
            client.close()
        return self.finish(result, started_at)

    def _ensure_index(
        self,
        client: Elasticsearch,
        source_index: str,
        target_index: str,
    ) -> None:
        if client.indices.exists(index=target_index):
            if self.options.truncate_existing:
                client.indices.delete(index=target_index)
            else:
                return
        mapping = self.manifest_schema(source_index)
        if mapping:
            client.indices.create(index=target_index, body={"mappings": mapping})
        else:
            client.indices.create(index=target_index)

    def _bulk_import(
        self,
        client: Elasticsearch,
        path: Path,
        target_index: str,
        result: ImportResult,
    ) -> int:
        imported = 0
        for ok, item in helpers.streaming_bulk(
            client,
            actions=self._actions(path, target_index),
            chunk_size=self.options.batch_size,
            max_retries=3,
            initial_backoff=1,
            max_backoff=30,
            raise_on_error=False,
            raise_on_exception=not self.options.continue_on_error,
        ):
            action_data = item.get("index") or item.get("create") or item.get("update") or item
            if ok:
                imported += 1
            else:
                result.failed_records.append(
                    {
                        "resource": target_index,
                        "document_id": action_data.get("_id"),
                        "error": action_data.get("error", action_data),
                    }
                )
                if not self.options.continue_on_error:
                    raise RuntimeError(f"Elasticsearch bulk import failed: {action_data}")
        return imported

    def _actions(self, path: Path, target_index: str) -> Iterator[dict[str, Any]]:
        with path.open("rb") as file_obj:
            line_number = 0
            while True:
                action_line = file_obj.readline()
                if not action_line:
                    break
                document_line = file_obj.readline()
                line_number += 2
                if not document_line:
                    raise ValueError(f"Malformed NDJSON in {path}: missing document line")
                action = loads_bytes(action_line)
                document = loads_bytes(document_line)
                index_action = action.get("index", {})
                document_id = index_action.get("_id")
                if not document_id:
                    raise ValueError(
                        f"Malformed NDJSON in {path}: missing _id near line {line_number}"
                    )
                action_doc = {
                    "_op_type": "index",
                    "_index": target_index,
                    "_id": document_id,
                    "_source": document,
                }
                if index_action.get("routing") is not None:
                    action_doc["_routing"] = index_action["routing"]
                yield action_doc

    @staticmethod
    def _count_bulk_docs(path: Path) -> int:
        with path.open("rb") as file_obj:
            lines = sum(1 for _ in file_obj)
        if lines % 2 != 0:
            raise ValueError(f"Malformed NDJSON in {path}: odd number of lines")
        return lines // 2
