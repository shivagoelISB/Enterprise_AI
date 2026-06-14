"""
Stage 1 Collector — Schema (Postgres + Milvus + Elasticsearch)
Each source is collected independently and fails gracefully.
Output: docs_data/schema.json

Usage:
    python scripts/collectors/collect_schema.py
    make collect-schema

Env vars:
    POSTGRES_URL        postgresql://user:pass@host:5432/dbname
    MILVUS_URL          host:port  (default localhost:19530)
    ELASTICSEARCH_URL   http://host:9200 (default http://localhost:9200)
"""

import json
import os
import sys
from datetime import datetime, timezone
from pathlib import Path

from dotenv import load_dotenv

load_dotenv()

DOCS_DATA = Path(__file__).resolve().parents[2] / "docs_data"
OUTPUT = DOCS_DATA / "schema.json"


# ─────────────────────────────────────────────────────────────────────────────
# PostgreSQL
# ─────────────────────────────────────────────────────────────────────────────

def collect_postgres() -> dict:
    try:
        import psycopg2
    except ImportError:
        return {"status": "failed", "error": "psycopg2 not installed"}

    # POSTGRES_URL preferred; fall back to DATABASE_URL for backward compat
    url = os.environ.get("POSTGRES_URL") or os.environ.get("DATABASE_URL")
    if not url:
        return {"status": "failed", "error": "POSTGRES_URL not set"}

    try:
        conn = psycopg2.connect(url)
    except Exception as exc:
        return {"status": "failed", "error": str(exc)}

    try:
        cur = conn.cursor()

        # --- columns ---
        cur.execute(
            """
            SELECT table_name, column_name, data_type, is_nullable,
                   column_default, character_maximum_length
            FROM information_schema.columns
            WHERE table_schema = 'public'
            ORDER BY table_name, ordinal_position
            """
        )
        tables: dict[str, dict] = {}
        for tname, cname, dtype, nullable, default, maxlen in cur.fetchall():
            if tname not in tables:
                tables[tname] = {
                    "name": tname,
                    "columns": [],
                    "primary_keys": [],
                    "foreign_keys": [],
                    "unique_constraints": [],
                    "indexes": [],
                }
            tables[tname]["columns"].append(
                {
                    "name": cname,
                    "type": dtype,
                    "nullable": nullable == "YES",
                    "default": default,
                    "max_length": maxlen,
                }
            )

        # --- primary keys ---
        cur.execute(
            """
            SELECT kcu.table_name, kcu.column_name
            FROM information_schema.table_constraints tc
            JOIN information_schema.key_column_usage kcu
              ON tc.constraint_name = kcu.constraint_name
             AND tc.table_schema    = kcu.table_schema
            WHERE tc.constraint_type = 'PRIMARY KEY'
              AND tc.table_schema    = 'public'
            ORDER BY kcu.table_name, kcu.ordinal_position
            """
        )
        for tname, col in cur.fetchall():
            if tname in tables:
                tables[tname]["primary_keys"].append(col)

        # --- foreign keys ---
        cur.execute(
            """
            SELECT kcu.table_name, kcu.column_name,
                   ccu.table_name AS ref_table, ccu.column_name AS ref_column
            FROM information_schema.table_constraints tc
            JOIN information_schema.key_column_usage kcu
              ON tc.constraint_name = kcu.constraint_name
             AND tc.table_schema    = kcu.table_schema
            JOIN information_schema.constraint_column_usage ccu
              ON tc.constraint_name = ccu.constraint_name
             AND tc.table_schema    = ccu.table_schema
            WHERE tc.constraint_type = 'FOREIGN KEY'
              AND tc.table_schema    = 'public'
            """
        )
        for tname, col, ref_table, ref_col in cur.fetchall():
            if tname in tables:
                tables[tname]["foreign_keys"].append(
                    {"column": col, "references": f"{ref_table}.{ref_col}"}
                )

        # --- unique constraints ---
        cur.execute(
            """
            SELECT kcu.table_name, kcu.column_name
            FROM information_schema.table_constraints tc
            JOIN information_schema.key_column_usage kcu
              ON tc.constraint_name = kcu.constraint_name
             AND tc.table_schema    = kcu.table_schema
            WHERE tc.constraint_type = 'UNIQUE'
              AND tc.table_schema    = 'public'
            ORDER BY kcu.table_name, kcu.column_name
            """
        )
        for tname, col in cur.fetchall():
            if tname in tables:
                tables[tname]["unique_constraints"].append(col)

        # --- indexes ---
        cur.execute(
            """
            SELECT tablename, indexname, indexdef
            FROM pg_indexes
            WHERE schemaname = 'public'
            ORDER BY tablename, indexname
            """
        )
        for tname, iname, idef in cur.fetchall():
            if tname in tables:
                cols: list[str] = []
                if "(" in idef:
                    cols_str = idef[idef.rfind("(") + 1: idef.rfind(")")]
                    cols = [c.strip() for c in cols_str.split(",")]
                tables[tname]["indexes"].append(
                    {
                        "name": iname,
                        "columns": cols,
                        "unique": "UNIQUE" in idef.upper(),
                        "definition": idef,
                    }
                )

        conn.close()
        return {"status": "ok", "tables": list(tables.values())}

    except Exception as exc:
        conn.close()
        return {"status": "failed", "error": str(exc)}


# ─────────────────────────────────────────────────────────────────────────────
# Milvus
# ─────────────────────────────────────────────────────────────────────────────

def collect_milvus() -> dict:
    try:
        from pymilvus import Collection, connections, utility
    except ImportError:
        return {"status": "failed", "error": "pymilvus not installed"}

    url = os.environ.get("MILVUS_URL", "localhost:19530")
    host, _, port = url.partition(":")
    port = port or "19530"

    try:
        connections.connect("schema_collector", host=host, port=port, timeout=5)
    except Exception as exc:
        return {"status": "failed", "error": f"Could not connect to Milvus at {url}: {exc}"}

    try:
        collection_names = utility.list_collections(using="schema_collector")
        collections_out = []

        for name in collection_names:
            try:
                col = Collection(name, using="schema_collector")
                schema = col.schema
                fields = []
                vector_dim = None
                for field in schema.fields:
                    field_info: dict = {
                        "name": field.name,
                        "dtype": str(field.dtype).split(".")[-1],
                        "is_primary": field.is_primary,
                        "auto_id": getattr(field, "auto_id", False),
                    }
                    # capture vector dimension
                    params = getattr(field, "params", {}) or {}
                    if "dim" in params:
                        field_info["dim"] = params["dim"]
                        vector_dim = params["dim"]
                    fields.append(field_info)

                # index info
                indexes = []
                try:
                    for idx in col.indexes:
                        indexes.append(
                            {
                                "field": idx.field_name,
                                "index_type": idx.params.get("index_type", ""),
                                "metric_type": idx.params.get("metric_type", ""),
                            }
                        )
                except Exception:
                    pass

                collections_out.append(
                    {
                        "name": name,
                        "description": schema.description or "",
                        "vector_dim": vector_dim,
                        "fields": fields,
                        "indexes": indexes,
                    }
                )
            except Exception as exc:
                collections_out.append({"name": name, "error": str(exc)})

        connections.disconnect("schema_collector")
        return {"status": "ok", "collections": collections_out}

    except Exception as exc:
        try:
            connections.disconnect("schema_collector")
        except Exception:
            pass
        return {"status": "failed", "error": str(exc)}


# ─────────────────────────────────────────────────────────────────────────────
# Elasticsearch
# ─────────────────────────────────────────────────────────────────────────────

def collect_elasticsearch() -> dict:
    try:
        from elasticsearch import Elasticsearch
    except ImportError:
        return {"status": "failed", "error": "elasticsearch package not installed"}

    url = os.environ.get("ELASTICSEARCH_URL", "http://localhost:9200")

    try:
        client = Elasticsearch(url, request_timeout=5)
        if not client.ping():
            return {"status": "failed", "error": f"Could not ping Elasticsearch at {url}"}
    except Exception as exc:
        return {"status": "failed", "error": f"Could not connect to Elasticsearch at {url}: {exc}"}

    try:
        # get all non-system indexes
        cat_rows = client.cat.indices(format="json", h="index,docs.count,store.size")
        index_names = [
            row["index"] for row in cat_rows
            if not row["index"].startswith(".")
        ]

        indexes_out = []
        for idx_name in index_names:
            doc_count = 0
            store_size = ""
            for row in cat_rows:
                if row["index"] == idx_name:
                    doc_count = int(row.get("docs.count") or 0)
                    store_size = row.get("store.size", "")

            # field mappings
            fields = []
            try:
                mapping_resp = client.indices.get_mapping(index=idx_name)
                mappings = mapping_resp[idx_name]["mappings"]
                properties = mappings.get("properties", {})
                for fname, fmeta in properties.items():
                    field_entry: dict = {"name": fname, "type": fmeta.get("type", "object")}
                    # capture vector dims for dense_vector fields
                    if fmeta.get("type") == "dense_vector":
                        field_entry["dims"] = fmeta.get("dims")
                    fields.append(field_entry)
            except Exception:
                pass

            indexes_out.append(
                {
                    "name": idx_name,
                    "doc_count": doc_count,
                    "store_size": store_size,
                    "fields": fields,
                }
            )

        return {"status": "ok", "indexes": indexes_out}

    except Exception as exc:
        return {"status": "failed", "error": str(exc)}


# ─────────────────────────────────────────────────────────────────────────────
# Main
# ─────────────────────────────────────────────────────────────────────────────

def main():
    DOCS_DATA.mkdir(exist_ok=True)

    pg     = collect_postgres()
    milvus = collect_milvus()
    es     = collect_elasticsearch()

    output = {
        "environment": os.environ.get("ENV", "dev"),
        "captured_at": datetime.now(timezone.utc).isoformat(),
        "postgres":        pg,
        "milvus":          milvus,
        "elasticsearch":   es,
    }
    OUTPUT.write_text(json.dumps(output, indent=2, default=str))

    def _summary(name: str, result: dict, count_key: str) -> str:
        if result["status"] == "ok":
            count = len(result.get(count_key, []))
            return f"  collect_schema {name}: OK — {count} {count_key}"
        return f"  collect_schema {name}: FAILED — {result['error']}"

    print(_summary("postgres",      pg,     "tables"))
    print(_summary("milvus",        milvus, "collections"))
    print(_summary("elasticsearch", es,     "indexes"))
    print(f"  → {OUTPUT}")

    # exit non-zero only if ALL three failed
    if all(r["status"] == "failed" for r in [pg, milvus, es]):
        sys.exit(1)


if __name__ == "__main__":
    main()
