"""Elasticsearch NDJSON bulk exporter."""

from __future__ import annotations

import logging
from pathlib import Path
from typing import Any

from elasticsearch import Elasticsearch, helpers
from tenacity import retry, stop_after_attempt, wait_exponential
from tqdm import tqdm

from export_tool.config import ExportConfig
from export_tool.exporters.base import BaseExporter
from export_tool.utils.json_utils import dumps
from export_tool.utils.manifest import ExportResult


class ElasticsearchExporter(BaseExporter):
    """Export Elasticsearch indices to bulk-restore compatible NDJSON."""

    system_name = "elasticsearch"

    def __init__(self, config: ExportConfig, logger: logging.Logger) -> None:
        super().__init__(config, logger)
        self.es_config = config.elasticsearch

    @retry(stop=stop_after_attempt(3), wait=wait_exponential(multiplier=1, min=1, max=10))
    def _client(self) -> Elasticsearch:
        basic_auth = (
            (self.es_config.user, self.es_config.password)
            if self.es_config.user or self.es_config.password
            else None
        )
        return Elasticsearch(
            self.es_config.host,
            basic_auth=basic_auth,
            request_timeout=self.es_config.request_timeout_seconds,
            retry_on_timeout=True,
            max_retries=3,
        )

    def export(self) -> ExportResult:
        self.output_dir.mkdir(parents=True, exist_ok=True)
        client = self._client()
        result = ExportResult(system=self.system_name)
        try:
            indices = sorted(client.indices.get(index="*").keys())
            for index_name in indices:
                if index_name.startswith(".") or not self.selected(index_name):
                    continue
                path, count, schema = self._export_index(client, index_name)
                result.files.append(path)
                result.counts[index_name] = count
                result.schemas[index_name] = schema
        finally:
            client.close()
        result.statistics["indices_exported"] = len(result.counts)
        return result

    def _export_index(
        self,
        client: Elasticsearch,
        index_name: str,
    ) -> tuple[Path, int, dict[str, Any]]:
        path = self.output_dir / f"{index_name}.ndjson"
        total = self._index_count(client, index_name)
        query: dict[str, Any] = {"query": {"match_all": {}}}
        if self.config.incremental and self.config.since:
            query = {
                "query": {
                    "range": {self.config.incremental_column: {"gte": self.config.since}}
                }
            }
        with path.open("wb") as file_obj, tqdm(
            total=total,
            desc=f"elasticsearch:{index_name}",
            unit="docs",
        ) as progress:
            count = 0
            for hit in helpers.scan(
                client,
                index=index_name,
                query=query,
                size=self.config.batch_size,
                preserve_order=False,
                scroll="5m",
                request_timeout=self.es_config.request_timeout_seconds,
            ):
                action = {"index": {"_index": index_name, "_id": hit.get("_id")}}
                if "_routing" in hit:
                    action["index"]["routing"] = hit["_routing"]
                file_obj.write(dumps(action) + b"\n")
                file_obj.write(dumps(hit.get("_source", {})) + b"\n")
                count += 1
                progress.update(1)
        mapping = client.indices.get_mapping(index=index_name)[index_name]["mappings"]
        return self.finalize_artifact(path), count, mapping

    def _index_count(self, client: Elasticsearch, index_name: str) -> int:
        if self.config.incremental and self.config.since:
            body = {
                "query": {
                    "range": {self.config.incremental_column: {"gte": self.config.since}}
                }
            }
            return int(client.count(index=index_name, body=body)["count"])
        return int(client.count(index=index_name)["count"])
