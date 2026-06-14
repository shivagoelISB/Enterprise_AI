# Enterprise AI Export Tool

Production-grade filesystem export utility for migrating Enterprise AI Platform data from PostgreSQL, Neo4j, Milvus, and Elasticsearch into portable artifacts.

## Setup

Create or update `.env` at the project root:

```bash
# Split-field configuration
POSTGRES_HOST=localhost
POSTGRES_PORT=5432
POSTGRES_DB=enterprise_ai
POSTGRES_USER=aiuser
POSTGRES_PASSWORD=
POSTGRES_SCHEMAS=public

NEO4J_URI=bolt://localhost:7687
NEO4J_USER=neo4j
NEO4J_PASSWORD=
NEO4J_DATABASE=

MILVUS_HOST=localhost
MILVUS_PORT=19530
MILVUS_USER=
MILVUS_PASSWORD=

ELASTICSEARCH_HOST=http://localhost:9200
ELASTICSEARCH_USER=
ELASTICSEARCH_PASSWORD=

PLATFORM_VERSION=0.1.0
EXPORT_INCREMENTAL_COLUMN=updated_at
```

The tool also supports the URL-style variables already used by this repo:

```bash
POSTGRES_URL=postgresql://aiuser:password@localhost:5432/enterprise_ai
MILVUS_URL=localhost:19530
ELASTICSEARCH_URL=http://localhost:9200
```

Split-field variables take precedence over URL-style variables when both are present.

## Installation

From the project root:

```bash
python3.11 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
```

## Example Commands

Export every configured system:

```bash
cd export_tool
python main.py --output-dir ./exports
```

With no system flags, unconfigured systems are skipped with a warning and recorded in `manifest.json`. If you pass an explicit system flag, missing configuration for that system is treated as an error.

Export selected systems:

```bash
python main.py --output-dir ./exports --postgres --milvus
```

Export Postgres only using `POSTGRES_URL` from the repo `.env`:

```bash
python main.py --output-dir ./exports --postgres
```

Use compression and larger batches:

```bash
python main.py --output-dir ./exports --compression zstd --batch-size 10000
```

Filter tables, collections, and indices with shell-style patterns:

```bash
python main.py --output-dir ./exports --postgres --include "documents*" --exclude "*_tmp"
```

Run an incremental export for sources that have the configured timestamp field:

```bash
python main.py --output-dir ./exports --incremental --since 2026-05-01T00:00:00Z
```

Run source exporters in parallel:

```bash
python main.py --output-dir ./exports --parallel
```

## Export Structure

```text
exports/
  manifest.json
  checksums.json
  postgres/
    <table_name>.parquet
  neo4j/
    nodes.csv
    relationships.csv
  milvus/
    <collection_name>.parquet
  elasticsearch/
    <index_name>.ndjson
```

Compression appends `.gz` or `.zst` to each source artifact. `manifest.json` records UTC export time, platform version, exported systems, counts, schemas, vector dimensions, file sizes, SHA256 checksums, export options, and any per-system failures. `checksums.json` contains a relative-path-to-SHA256 map for every exported data file.

## Restore Considerations

PostgreSQL Parquet files preserve column names and most native scalar types. Restore with a trusted Parquet-capable loader and apply schema migrations before loading data.

Neo4j CSV uses `elementId()` values as portable reference IDs for the export. Recreate nodes first, map exported `node_id` values to new node IDs, then create relationships from `source_node_id` and `target_node_id`.

Milvus Parquet files include primary keys, vector fields, and scalar metadata. Create target collections with matching vector dimensions from `manifest.json` before loading rows.

Elasticsearch NDJSON is in bulk API format:

```json
{ "index": { "_index": "index_name", "_id": "document_id" } }
{ "field": "value" }
```

Create index templates, mappings, analyzers, and ingest pipelines in the target environment before bulk loading if exact search behavior matters.
