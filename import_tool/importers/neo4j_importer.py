"""Neo4j CSV importer."""

from __future__ import annotations

import csv
import re
from collections import defaultdict
from collections.abc import Iterator
from pathlib import Path
from typing import Any

from neo4j import GraphDatabase
from tenacity import retry, stop_after_attempt, wait_exponential

from import_tool.importers.base import BaseImporter, ImportResult
from import_tool.utils.batching import batched
from import_tool.utils.json_utils import loads_bytes


class Neo4jImporter(BaseImporter):
    """Import nodes.csv and relationships.csv into Neo4j."""

    system_name = "neo4j"

    @retry(stop=stop_after_attempt(3), wait=wait_exponential(multiplier=1, min=1, max=10))
    def _driver(self) -> Any:
        return GraphDatabase.driver(
            self.settings.neo4j_uri,
            auth=(self.settings.neo4j_user, self.settings.neo4j_password),
        )

    def import_data(self) -> ImportResult:
        result, started_at = self.timed_result()
        nodes_path = self.input_dir / "neo4j" / "nodes.csv"
        relationships_path = self.input_dir / "neo4j" / "relationships.csv"
        if not nodes_path.exists():
            result.errors.append("neo4j/nodes.csv is missing")
            return self.finish(result, started_at)
        if not relationships_path.exists():
            result.errors.append("neo4j/relationships.csv is missing")
            return self.finish(result, started_at)
        if self.options.dry_run:
            result.imported_counts["nodes"] = self._count_csv_rows(nodes_path)
            result.imported_counts["relationships"] = self._count_csv_rows(relationships_path)
            return self.finish(result, started_at)

        driver = self._driver()
        try:
            with driver.session(**self._session_kwargs()) as session:
                if self.options.truncate_existing:
                    session.run("MATCH (n) DETACH DELETE n").consume()
                session.run(
                    "CREATE CONSTRAINT imported_node_id IF NOT EXISTS "
                    "FOR (n:ImportedNode) REQUIRE n.node_id IS UNIQUE"
                ).consume()
            result.imported_counts["nodes"] = self._import_nodes(driver, nodes_path, result)
            result.imported_counts["relationships"] = self._import_relationships(
                driver,
                relationships_path,
                result,
            )
        except Exception as exc:
            result.errors.append(str(exc))
            if not self.options.continue_on_error:
                raise
        finally:
            driver.close()
        return self.finish(result, started_at)

    def _session_kwargs(self) -> dict[str, str]:
        return {"database": self.settings.neo4j_database} if self.settings.neo4j_database else {}

    def _import_nodes(self, driver: Any, path: Path, result: ImportResult) -> int:
        imported = 0
        for batch in batched(self._iter_nodes(path), self.options.batch_size):
            grouped: dict[tuple[str, ...], list[dict[str, Any]]] = defaultdict(list)
            for row in batch:
                labels = tuple(row.pop("_labels"))
                grouped[labels].append(row)
            with driver.session(**self._session_kwargs()) as session:
                for labels, rows in grouped.items():
                    cypher = self._node_cypher(labels)
                    try:
                        session.run(cypher, rows=rows).consume()
                        imported += len(rows)
                    except Exception as exc:
                        result.failed_records.append({"resource": "nodes", "error": str(exc)})
                        if not self.options.continue_on_error:
                            raise
        return imported

    def _import_relationships(self, driver: Any, path: Path, result: ImportResult) -> int:
        imported = 0
        for batch in batched(self._iter_relationships(path), self.options.batch_size):
            grouped: dict[str, list[dict[str, Any]]] = defaultdict(list)
            for row in batch:
                rel_type = row.pop("_relationship_type")
                grouped[rel_type].append(row)
            with driver.session(**self._session_kwargs()) as session:
                for rel_type, rows in grouped.items():
                    cypher = self._relationship_cypher(rel_type)
                    try:
                        session.run(cypher, rows=rows).consume()
                        imported += len(rows)
                    except Exception as exc:
                        result.failed_records.append(
                            {"resource": "relationships", "type": rel_type, "error": str(exc)}
                        )
                        if not self.options.continue_on_error:
                            raise
        return imported

    def _iter_nodes(self, path: Path) -> Iterator[dict[str, Any]]:
        with path.open("r", newline="", encoding="utf-8") as file_obj:
            reader = csv.DictReader(file_obj)
            for row in reader:
                node_id = row.pop("node_id")
                labels = [
                    self._sanitize_identifier(label)
                    for label in row.pop("labels", "").split("|")
                    if label
                ]
                properties = self._properties(row)
                properties["node_id"] = node_id
                yield {"node_id": node_id, "props": properties, "_labels": labels}

    def _iter_relationships(self, path: Path) -> Iterator[dict[str, Any]]:
        with path.open("r", newline="", encoding="utf-8") as file_obj:
            reader = csv.DictReader(file_obj)
            for row in reader:
                relationship_id = row.pop("relationship_id", "")
                rel_type = self._sanitize_identifier(row.pop("relationship_type"))
                source_node_id = row.pop("source_node_id")
                target_node_id = row.pop("target_node_id")
                properties = self._properties(row)
                if relationship_id:
                    properties["relationship_id"] = relationship_id
                yield {
                    "relationship_id": relationship_id
                    or f"{source_node_id}:{rel_type}:{target_node_id}",
                    "source_node_id": source_node_id,
                    "target_node_id": target_node_id,
                    "props": properties,
                    "_relationship_type": rel_type,
                }

    @staticmethod
    def _properties(row: dict[str, str]) -> dict[str, Any]:
        properties: dict[str, Any] = {}
        for key, value in row.items():
            if value == "":
                continue
            properties[key] = Neo4jImporter._parse_value(value)
        return properties

    @staticmethod
    def _parse_value(value: str) -> Any:
        stripped = value.strip()
        if stripped.startswith(("{", "[")):
            try:
                return loads_bytes(stripped.encode("utf-8"))
            except Exception:
                return value
        return value

    @staticmethod
    def _sanitize_identifier(value: str) -> str:
        sanitized = re.sub(r"[^A-Za-z0-9_]", "_", value.strip())
        if not sanitized:
            return "RELATED_TO"
        if sanitized[0].isdigit():
            sanitized = f"_{sanitized}"
        return sanitized

    @staticmethod
    def _node_cypher(labels: tuple[str, ...]) -> str:
        label_sql = "".join(f":`{label}`" for label in labels)
        return (
            "UNWIND $rows AS row "
            "MERGE (n:ImportedNode {node_id: row.node_id}) "
            f"SET n{label_sql} "
            "SET n += row.props"
        )

    @staticmethod
    def _relationship_cypher(rel_type: str) -> str:
        return (
            "UNWIND $rows AS row "
            "MATCH (s:ImportedNode {node_id: row.source_node_id}) "
            "MATCH (t:ImportedNode {node_id: row.target_node_id}) "
            f"MERGE (s)-[r:`{rel_type}` "
            "{import_relationship_id: row.relationship_id}]->(t) "
            "SET r += row.props"
        )

    @staticmethod
    def _count_csv_rows(path: Path) -> int:
        with path.open("r", newline="", encoding="utf-8") as file_obj:
            return max(sum(1 for _ in file_obj) - 1, 0)

