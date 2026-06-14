"""Configuration models for the export utility."""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path
from typing import Literal
from urllib.parse import urlparse

from dotenv import load_dotenv

CompressionType = Literal["none", "gzip", "zstd"]


def _getenv(name: str, default: str = "") -> str:
    return os.getenv(name, default).strip()


def _getint(name: str, default: int) -> int:
    raw = _getenv(name)
    return int(raw) if raw else default


def _csv_env(name: str, default: tuple[str, ...] = ()) -> tuple[str, ...]:
    raw = _getenv(name)
    if not raw:
        return default
    return tuple(part.strip() for part in raw.split(",") if part.strip())


def _parse_postgres_url(url: str) -> dict[str, str | int]:
    """Parse POSTGRES_URL into split connection fields."""
    if not url:
        return {}
    parsed = urlparse(url)
    return {
        "host": parsed.hostname or "",
        "port": parsed.port or 5432,
        "database": parsed.path.lstrip("/"),
        "user": parsed.username or "",
        "password": parsed.password or "",
    }


def _parse_host_port(value: str, default_port: int) -> tuple[str, int]:
    """Parse host:port, scheme://host:port, or bare host values."""
    if not value:
        return "", default_port
    parsed = urlparse(value if "://" in value else f"tcp://{value}")
    return parsed.hostname or value, parsed.port or default_port


@dataclass(frozen=True)
class PostgresConfig:
    """PostgreSQL connection and export settings."""

    host: str = "localhost"
    port: int = 5432
    database: str = ""
    user: str = ""
    password: str = ""
    schemas: tuple[str, ...] = ("public",)

    @property
    def enabled(self) -> bool:
        return not self.missing_fields()

    def missing_fields(self) -> list[str]:
        """Return required fields that are not configured."""
        missing = []
        if not self.host:
            missing.append("POSTGRES_HOST or POSTGRES_URL host")
        if not self.database:
            missing.append("POSTGRES_DB or POSTGRES_URL database")
        if not self.user:
            missing.append("POSTGRES_USER or POSTGRES_URL user")
        if not self.password:
            missing.append("POSTGRES_PASSWORD or POSTGRES_URL password")
        return missing

    @property
    def sqlalchemy_url(self) -> str:
        return (
            f"postgresql+psycopg2://{self.user}:{self.password}"
            f"@{self.host}:{self.port}/{self.database}"
        )


@dataclass(frozen=True)
class Neo4jConfig:
    """Neo4j connection settings."""

    uri: str = "bolt://localhost:7687"
    user: str = ""
    password: str = ""
    database: str | None = None

    @property
    def enabled(self) -> bool:
        return not self.missing_fields()

    def missing_fields(self) -> list[str]:
        """Return required fields that are not configured."""
        missing = []
        if not self.uri:
            missing.append("NEO4J_URI")
        if not self.user:
            missing.append("NEO4J_USER")
        if not self.password:
            missing.append("NEO4J_PASSWORD")
        return missing


@dataclass(frozen=True)
class MilvusConfig:
    """Milvus connection settings."""

    host: str = "localhost"
    port: int = 19530
    user: str = ""
    password: str = ""
    alias: str = "export_tool"

    @property
    def enabled(self) -> bool:
        return not self.missing_fields()

    def missing_fields(self) -> list[str]:
        """Return required fields that are not configured."""
        return [] if self.host and self.port else ["MILVUS_HOST/MILVUS_URL"]


@dataclass(frozen=True)
class ElasticsearchConfig:
    """Elasticsearch connection settings."""

    host: str = "http://localhost:9200"
    user: str = ""
    password: str = ""
    request_timeout_seconds: int = 120

    @property
    def enabled(self) -> bool:
        return not self.missing_fields()

    def missing_fields(self) -> list[str]:
        """Return required fields that are not configured."""
        return [] if self.host else ["ELASTICSEARCH_HOST or ELASTICSEARCH_URL"]


@dataclass(frozen=True)
class ExportConfig:
    """Top-level export configuration."""

    output_dir: Path
    compression: CompressionType = "none"
    batch_size: int = 5_000
    platform_version: str = "unknown"
    incremental: bool = False
    incremental_column: str = "updated_at"
    since: str | None = None
    include: tuple[str, ...] = ()
    exclude: tuple[str, ...] = ()
    parallel: bool = False
    postgres: PostgresConfig = field(default_factory=PostgresConfig)
    neo4j: Neo4jConfig = field(default_factory=Neo4jConfig)
    milvus: MilvusConfig = field(default_factory=MilvusConfig)
    elasticsearch: ElasticsearchConfig = field(default_factory=ElasticsearchConfig)

    @classmethod
    def from_env(
        cls,
        output_dir: Path,
        compression: CompressionType,
        batch_size: int,
        incremental: bool,
        since: str | None,
        include: tuple[str, ...],
        exclude: tuple[str, ...],
        parallel: bool,
    ) -> "ExportConfig":
        load_dotenv()
        postgres_url = _parse_postgres_url(_getenv("POSTGRES_URL"))
        milvus_host, milvus_port = _parse_host_port(_getenv("MILVUS_URL"), 19530)
        elasticsearch_host = _getenv("ELASTICSEARCH_HOST") or _getenv("ELASTICSEARCH_URL")
        return cls(
            output_dir=output_dir,
            compression=compression,
            batch_size=batch_size,
            platform_version=_getenv("PLATFORM_VERSION", "unknown"),
            incremental=incremental,
            incremental_column=_getenv("EXPORT_INCREMENTAL_COLUMN", "updated_at"),
            since=since or _getenv("EXPORT_SINCE") or None,
            include=include or _csv_env("EXPORT_INCLUDE"),
            exclude=exclude or _csv_env("EXPORT_EXCLUDE"),
            parallel=parallel,
            postgres=PostgresConfig(
                host=_getenv("POSTGRES_HOST") or str(postgres_url.get("host", "localhost")),
                port=_getint("POSTGRES_PORT", int(postgres_url.get("port", 5432))),
                database=_getenv("POSTGRES_DB") or str(postgres_url.get("database", "")),
                user=_getenv("POSTGRES_USER") or str(postgres_url.get("user", "")),
                password=_getenv("POSTGRES_PASSWORD") or str(postgres_url.get("password", "")),
                schemas=_csv_env("POSTGRES_SCHEMAS", ("public",)),
            ),
            neo4j=Neo4jConfig(
                uri=_getenv("NEO4J_URI", "bolt://localhost:7687"),
                user=_getenv("NEO4J_USER"),
                password=_getenv("NEO4J_PASSWORD"),
                database=_getenv("NEO4J_DATABASE") or None,
            ),
            milvus=MilvusConfig(
                host=_getenv("MILVUS_HOST") or milvus_host,
                port=_getint("MILVUS_PORT", milvus_port),
                user=_getenv("MILVUS_USER"),
                password=_getenv("MILVUS_PASSWORD"),
            ),
            elasticsearch=ElasticsearchConfig(
                host=elasticsearch_host,
                user=_getenv("ELASTICSEARCH_USER"),
                password=_getenv("ELASTICSEARCH_PASSWORD"),
                request_timeout_seconds=_getint("ELASTICSEARCH_TIMEOUT_SECONDS", 120),
            ),
        )
