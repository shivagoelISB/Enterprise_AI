"""Neo4j graph exporter."""

from __future__ import annotations

import csv
import logging
from pathlib import Path
from typing import Any

from neo4j import GraphDatabase
from tenacity import retry, stop_after_attempt, wait_exponential
from tqdm import tqdm

from export_tool.config import ExportConfig
from export_tool.exporters.base import BaseExporter, safe_export_value
from export_tool.utils.json_utils import dumps
from export_tool.utils.manifest import ExportResult


class Neo4jExporter(BaseExporter):
    """Export Neo4j nodes and relationships to portable CSV files."""

    system_name = "neo4j"

    def __init__(self, config: ExportConfig, logger: logging.Logger) -> None:
        super().__init__(config, logger)
        self.neo_config = config.neo4j

    @retry(stop=stop_after_attempt(3), wait=wait_exponential(multiplier=1, min=1, max=10))
    def _driver(self) -> Any:
        return GraphDatabase.driver(
            self.neo_config.uri,
            auth=(self.neo_config.user, self.neo_config.password),
        )

    def export(self) -> ExportResult:
        if not self.neo_config.enabled:
            raise RuntimeError("Neo4j credentials are incomplete")
        self.output_dir.mkdir(parents=True, exist_ok=True)
        result = ExportResult(system=self.system_name)
        driver = self._driver()
        try:
            node_keys, relationship_keys = self._collect_property_keys(driver)
            nodes_path, node_count = self._export_nodes(driver, node_keys)
            rels_path, rel_count = self._export_relationships(driver, relationship_keys)
        finally:
            driver.close()

        result.files.extend([nodes_path, rels_path])
        result.counts = {"nodes": node_count, "relationships": rel_count}
        result.schemas = {
            "nodes": ["node_id", "labels", *node_keys],
            "relationships": [
                "relationship_id",
                "relationship_type",
                "source_node_id",
                "target_node_id",
                *relationship_keys,
            ],
        }
        return result

    def _session_kwargs(self) -> dict[str, str]:
        return {"database": self.neo_config.database} if self.neo_config.database else {}

    def _collect_property_keys(self, driver: Any) -> tuple[list[str], list[str]]:
        with driver.session(**self._session_kwargs()) as session:
            node_keys = session.run(
                "MATCH (n) UNWIND keys(n) AS key RETURN collect(DISTINCT key) AS keys"
            ).single()["keys"]
            relationship_keys = session.run(
                "MATCH ()-[r]->() UNWIND keys(r) AS key RETURN collect(DISTINCT key) AS keys"
            ).single()["keys"]
        return sorted(node_keys or []), sorted(relationship_keys or [])

    def _export_nodes(self, driver: Any, property_keys: list[str]) -> tuple[Path, int]:
        path = self.output_dir / "nodes.csv"
        query = (
            "MATCH (n) RETURN elementId(n) AS node_id, labels(n) AS labels, "
            "properties(n) AS properties ORDER BY node_id"
        )
        with path.open("w", newline="", encoding="utf-8") as file_obj:
            writer = csv.DictWriter(file_obj, fieldnames=["node_id", "labels", *property_keys])
            writer.writeheader()
            count = 0
            with driver.session(**self._session_kwargs()) as session:
                records = session.run(query, fetch_size=self.config.batch_size)
                for record in tqdm(records, desc="neo4j:nodes", unit="nodes"):
                    properties = record["properties"] or {}
                    row = {
                        "node_id": record["node_id"],
                        "labels": "|".join(record["labels"] or []),
                    }
                    row.update({key: self._csv_value(properties.get(key)) for key in property_keys})
                    writer.writerow(row)
                    count += 1
        return self.finalize_artifact(path), count

    def _export_relationships(self, driver: Any, property_keys: list[str]) -> tuple[Path, int]:
        path = self.output_dir / "relationships.csv"
        query = (
            "MATCH (s)-[r]->(t) RETURN elementId(r) AS relationship_id, "
            "type(r) AS relationship_type, "
            "elementId(s) AS source_node_id, elementId(t) AS target_node_id, "
            "properties(r) AS properties ORDER BY relationship_id"
        )
        columns = [
            "relationship_id",
            "relationship_type",
            "source_node_id",
            "target_node_id",
            *property_keys,
        ]
        with path.open("w", newline="", encoding="utf-8") as file_obj:
            writer = csv.DictWriter(file_obj, fieldnames=columns)
            writer.writeheader()
            count = 0
            with driver.session(**self._session_kwargs()) as session:
                records = session.run(query, fetch_size=self.config.batch_size)
                for record in tqdm(records, desc="neo4j:relationships", unit="rels"):
                    properties = record["properties"] or {}
                    row = {
                        "relationship_id": record["relationship_id"],
                        "relationship_type": record["relationship_type"],
                        "source_node_id": record["source_node_id"],
                        "target_node_id": record["target_node_id"],
                    }
                    row.update({key: self._csv_value(properties.get(key)) for key in property_keys})
                    writer.writerow(row)
                    count += 1
        return self.finalize_artifact(path), count

    @staticmethod
    def _csv_value(value: Any) -> str | int | float | bool | None:
        cleaned = safe_export_value(value)
        if isinstance(cleaned, dict | list):
            return dumps(cleaned).decode("utf-8")
        return cleaned
