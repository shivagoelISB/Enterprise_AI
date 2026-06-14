# Enterprise AI Import Tool

Production-grade import utility for restoring Enterprise AI Platform exports into a client environment.

## Installation

From the project root:

```bash
python3.11 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
```

## `.env` Setup

The tool reads target connection settings from `.env`:

```bash
POSTGRES_HOST=localhost
POSTGRES_PORT=5432
POSTGRES_DB=enterprise_ai
POSTGRES_USER=aiuser
POSTGRES_PASSWORD=
POSTGRES_SCHEMA=public

NEO4J_URI=bolt://localhost:7687
NEO4J_USER=neo4j
NEO4J_PASSWORD=
NEO4J_DATABASE=

MILVUS_HOST=localhost
MILVUS_PORT=19530
MILVUS_DB_NAME=default
MILVUS_INDEX_TYPE=AUTOINDEX
MILVUS_METRIC_TYPE=COSINE

ELASTICSEARCH_HOST=http://localhost:9200
ELASTICSEARCH_USER=
ELASTICSEARCH_PASSWORD=
ES_INDEX_PREFIX=

IMPORT_BATCH_SIZE=1000
IMPORT_TRUNCATE_EXISTING=false
IMPORT_CONTINUE_ON_ERROR=false
TARGET_ENVIRONMENT=client
```

## Commands

Import every system listed in `manifest.json`:

```bash
cd import_tool
python main.py --input-dir ../export_tool/exports
```

Selective imports:

```bash
python main.py --input-dir ./exports --postgres
python main.py --input-dir ./exports --neo4j
python main.py --input-dir ./exports --milvus
python main.py --input-dir ./exports --elasticsearch
```

Dry run without writes:

```bash
python main.py --input-dir ./exports --dry-run
```

Validation only:

```bash
python main.py --input-dir ./exports --validate-only
```

Truncate target resources before import:

```bash
python main.py --input-dir ./exports --truncate-existing
```

Use filters and a custom batch size:

```bash
python main.py --input-dir ./exports --include "documents*" --batch-size 5000
```

Prefix Elasticsearch target indices:

```bash
python main.py --input-dir ./exports --elasticsearch --es-index-prefix client_
```

## Validation

Before importing, the tool validates:

- `manifest.json` exists
- `checksums.json` exists unless `--skip-checksums` is used
- files listed in the manifest exist
- file sizes match manifest metadata
- SHA256 checksums match
- system counts and schema metadata are present where available

Validation failures stop the import unless `--continue-on-error` is passed.

## Truncate vs Append

PostgreSQL creates missing tables and appends by default. With `--truncate-existing`, it truncates each target table before loading.

Neo4j uses `MERGE` for nodes and relationships and is safe to rerun. With `--truncate-existing`, it clears the target graph first.

Milvus creates missing collections from manifest and Parquet schema metadata. With `--truncate-existing`, it drops and recreates matching collections.

Elasticsearch indexes documents by original `_id`, so reruns overwrite matching documents. With `--truncate-existing`, it deletes and recreates target indices first.

## Import Report

Every run writes:

```text
exports/imports/import_report.json
```

The report includes timestamp, target environment, imported systems, counts, skipped files, failed records, validation status, checksum status, and duration per system.

## Known Limitations

- Compressed export artifacts must be decompressed before import.
- PostgreSQL foreign-key dependency order is honored only if dependency metadata exists in the manifest; otherwise reference-like tables are loaded first, then alphabetical order.
- Neo4j dynamic labels and relationship types are sanitized to valid identifiers.
- Milvus collection recreation depends on vector dimension metadata in `manifest.json`.
- Elasticsearch analyzers, ingest pipelines, and templates should be pre-created if the target cluster needs exact production search behavior.

## Troubleshooting

- Check `imports/import_report.json` first; it contains validation and per-system errors.
- Use `--validate-only` to isolate artifact integrity issues.
- Use `--dry-run` to validate schemas and count planned imports without writing.
- Use `--continue-on-error` for multi-system migrations where one backend is temporarily unavailable.
- For Milvus vector errors, compare the failing field with `manifest.json.vector_dimensions`.

