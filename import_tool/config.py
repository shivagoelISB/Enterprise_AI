"""Runtime configuration for the import utility."""

from __future__ import annotations

from pathlib import Path
from typing import Literal

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict

ImportSystem = Literal["postgres", "neo4j", "milvus", "elasticsearch"]


class ImportSettings(BaseSettings):
    """Environment-backed target connection settings."""

    model_config = SettingsConfigDict(env_file=(".env", "../.env"), extra="ignore")

    postgres_host: str = "localhost"
    postgres_port: int = 5432
    postgres_db: str = ""
    postgres_user: str = ""
    postgres_password: str = ""
    postgres_schema: str = "public"

    neo4j_uri: str = "bolt://localhost:7687"
    neo4j_user: str = ""
    neo4j_password: str = ""
    neo4j_database: str | None = None

    milvus_host: str = "localhost"
    milvus_port: int = 19530
    milvus_user: str = ""
    milvus_password: str = ""
    milvus_db_name: str = "default"
    milvus_index_type: str = "AUTOINDEX"
    milvus_metric_type: str = "COSINE"

    elasticsearch_host: str = "http://localhost:9200"
    elasticsearch_user: str = ""
    elasticsearch_password: str = ""
    elasticsearch_timeout_seconds: int = 120

    es_index_prefix: str = ""
    import_batch_size: int = 1000
    import_truncate_existing: bool = False
    import_continue_on_error: bool = False
    target_environment: str = Field(default="client", validation_alias="TARGET_ENVIRONMENT")

    @property
    def postgres_url(self) -> str:
        """Return a SQLAlchemy URL for target PostgreSQL."""
        return (
            f"postgresql+psycopg2://{self.postgres_user}:{self.postgres_password}"
            f"@{self.postgres_host}:{self.postgres_port}/{self.postgres_db}"
        )


class ImportOptions(BaseSettings):
    """CLI-controlled import behavior."""

    input_dir: Path
    systems: tuple[ImportSystem, ...]
    dry_run: bool = False
    validate_only: bool = False
    truncate_existing: bool = False
    skip_checksums: bool = False
    batch_size: int = 1000
    continue_on_error: bool = False
    postgres_schema: str = "public"
    es_index_prefix: str = ""
    include: tuple[str, ...] = ()
    exclude: tuple[str, ...] = ()
    resume: bool = False
