"""
Stage 1 Collector — Platform Health Snapshot
Queries PostgreSQL, Milvus, and Elasticsearch for document/vector/index counts.
Output: docs_data/health.json

Usage:
    python scripts/collectors/collect_health.py
    make collect-health
"""

import json
import os
import sys
from datetime import datetime, timezone
from pathlib import Path

from dotenv import load_dotenv

load_dotenv()

DOCS_DATA = Path(__file__).resolve().parents[2] / "docs_data"
OUTPUT = DOCS_DATA / "health.json"


def _collect_postgres() -> dict:
    url = os.environ.get("POSTGRES_URL") or os.environ.get("DATABASE_URL")
    if not url:
        return {"status": "unavailable", "error": "POSTGRES_URL not set"}
    try:
        import psycopg2

        conn = psycopg2.connect(url)
        cur = conn.cursor()

        def _count(query: str) -> int:
            cur.execute(query)
            return cur.fetchone()[0]

        result = {
            "status": "ok",
            "active_documents": _count("SELECT COUNT(*) FROM documents WHERE is_active = true"),
            "active_users": _count("SELECT COUNT(*) FROM users WHERE is_active = true"),
            "collections": _count("SELECT COUNT(*) FROM collections"),
            "groups": _count("SELECT COUNT(*) FROM groups"),
        }
        cur.close()
        conn.close()
        return result
    except Exception as exc:
        return {"status": "unavailable", "error": str(exc)}


def _collect_milvus() -> dict:
    host = os.environ.get("MILVUS_HOST", "localhost")
    port = int(os.environ.get("MILVUS_PORT", "19530"))
    # Also support MILVUS_URL = "host:port"
    milvus_url = os.environ.get("MILVUS_URL", "")
    if milvus_url and ":" in milvus_url:
        parts = milvus_url.rsplit(":", 1)
        host = parts[0]
        try:
            port = int(parts[1])
        except ValueError:
            pass

    try:
        from pymilvus import Collection, connections, utility

        connections.connect(alias="health_collector", host=host, port=port)
        collection_name = "document_chunks"
        if utility.has_collection(collection_name, using="health_collector"):
            col = Collection(collection_name, using="health_collector")
            col.flush()
            vector_count = col.num_entities
        else:
            vector_count = 0
        connections.disconnect("health_collector")
        return {"status": "ok", "document_chunks_vectors": vector_count}
    except Exception as exc:
        return {"status": "unavailable", "error": str(exc)}


def _collect_elasticsearch() -> dict:
    es_url = os.environ.get("ELASTICSEARCH_URL", "http://localhost:9200").rstrip("/")
    try:
        from elasticsearch import Elasticsearch

        es = Elasticsearch(es_url, request_timeout=10)
        if not es.ping():
            return {"status": "unavailable", "error": "ping failed"}

        index_name = "document_chunks"
        stats = es.indices.stats(index=index_name)
        totals = stats["_all"]["total"]
        doc_count = totals["docs"]["count"]
        size_bytes = totals["store"]["size_in_bytes"]

        if size_bytes >= 1_048_576:
            size_str = f"{size_bytes / 1_048_576:.1f} MB"
        else:
            size_str = f"{size_bytes / 1024:.1f} KB"

        return {
            "status": "ok",
            "document_chunks_count": doc_count,
            "document_chunks_size": size_str,
        }
    except Exception as exc:
        return {"status": "unavailable", "error": str(exc)}


def main():
    DOCS_DATA.mkdir(exist_ok=True)

    pg = _collect_postgres()
    mv = _collect_milvus()
    es = _collect_elasticsearch()

    overall = "ok" if any(s["status"] == "ok" for s in [pg, mv, es]) else "unavailable"

    output = {
        "environment": os.environ.get("ENV", "dev"),
        "captured_at": datetime.now(timezone.utc).isoformat(),
        "status": overall,
        "postgresql": pg,
        "milvus": mv,
        "elasticsearch": es,
    }
    OUTPUT.write_text(json.dumps(output, indent=2, default=str))

    for name, result in [("postgres", pg), ("milvus", mv), ("elasticsearch", es)]:
        if result["status"] == "ok":
            metrics = {k: v for k, v in result.items() if k != "status"}
            print(f"collect_health {name}: OK — {metrics}")
        else:
            print(f"collect_health {name}: UNAVAILABLE — {result.get('error', '')}", file=sys.stderr)

    print(f"collect_health: written → {OUTPUT}")


if __name__ == "__main__":
    main()
