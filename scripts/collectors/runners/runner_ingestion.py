"""
Stage 1 Runner — Document Ingestion Workflow
Exercises the ingestion pipeline end-to-end using a minimal sample PDF,
timing each step and recording record counts.
Output: docs_data/workflow_ingestion.json

Usage:
    python scripts/collectors/runners/runner_ingestion.py
"""

import io
import json
import logging
import os
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

from dotenv import load_dotenv

load_dotenv()

# Allow running from repo root
REPO_ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(REPO_ROOT))

DOCS_DATA = REPO_ROOT / "docs_data"
OUTPUT = DOCS_DATA / "workflow_ingestion.json"
FIXTURES_DIR = REPO_ROOT / "tests" / "fixtures"

logging.basicConfig(level=logging.WARNING)  # suppress pipeline noise during runner


# ---------------------------------------------------------------------------
# Minimal PDF factory
# ---------------------------------------------------------------------------

def _make_sample_pdf() -> bytes:
    """Create a minimal valid PDF in memory without external libraries."""
    content = (
        "%PDF-1.4\n"
        "1 0 obj\n<< /Type /Catalog /Pages 2 0 R >>\nendobj\n"
        "2 0 obj\n<< /Type /Pages /Kids [3 0 R] /Count 1 >>\nendobj\n"
        "3 0 obj\n<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792]\n"
        "   /Contents 4 0 R /Resources << /Font << /F1 5 0 R >> >> >>\nendobj\n"
        "4 0 obj\n<< /Length 44 >>\nstream\n"
        "BT /F1 12 Tf 100 700 Td (Sample Report) Tj ET\n"
        "endstream\nendobj\n"
        "5 0 obj\n<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>\nendobj\n"
        "xref\n0 6\n0000000000 65535 f \n"
        "0000000009 00000 n \n0000000058 00000 n \n0000000115 00000 n \n"
        "0000000274 00000 n \n0000000368 00000 n \n"
        "trailer\n<< /Size 6 /Root 1 0 R >>\nstartxref\n457\n%%EOF\n"
    )
    return content.encode("latin-1")


def _ensure_sample_pdf() -> Path:
    FIXTURES_DIR.mkdir(parents=True, exist_ok=True)
    pdf_path = FIXTURES_DIR / "sample_report.pdf"
    if not pdf_path.exists():
        pdf_path.write_bytes(_make_sample_pdf())
    return pdf_path


# ---------------------------------------------------------------------------
# Step helpers
# ---------------------------------------------------------------------------

def _ms(start: float) -> int:
    return int((time.time() - start) * 1000)


def run_ingestion_workflow() -> dict:
    errors: list[str] = []
    steps: list[dict] = []
    models_used = {
        "embedding": os.environ.get("EMBEDDING_MODEL", "paraphrase-multilingual-MiniLM-L12-v2"),
        "llm": os.environ.get("LLM_MODEL", ""),
    }

    pdf_path = _ensure_sample_pdf()
    file_bytes = pdf_path.read_bytes()
    input_info = {"file": pdf_path.name, "size_bytes": len(file_bytes)}

    # ------------------------------------------------------------------ #
    # Step 1 — upload to MinIO                                            #
    # ------------------------------------------------------------------ #
    t0 = time.time()
    minio_key = f"runner/{pdf_path.name}"
    try:
        from minio import Minio

        minio_client = Minio(
            os.environ.get("MINIO_ENDPOINT", "localhost:9000"),
            access_key=os.environ.get("MINIO_ROOT_USER", "admin"),
            secret_key=os.environ.get("MINIO_ROOT_PASSWORD", "devpassword123"),
            secure=False,
        )
        bucket = os.environ.get("MINIO_BUCKET", "enterprise-ai-docs")
        if not minio_client.bucket_exists(bucket):
            minio_client.make_bucket(bucket)
        minio_client.put_object(
            bucket, minio_key, io.BytesIO(file_bytes), length=len(file_bytes),
            content_type="application/pdf",
        )
        steps.append({"name": "upload", "duration_ms": _ms(t0), "records_out": 1})
    except Exception as exc:
        errors.append(f"upload: {exc}")
        steps.append({"name": "upload", "duration_ms": _ms(t0), "records_out": 0})

    # ------------------------------------------------------------------ #
    # Step 2 — register document in Postgres                              #
    # ------------------------------------------------------------------ #
    t0 = time.time()
    doc_id = None
    try:
        from src.data.relational.database import SessionLocal
        from src.data.repositories.document_repository import register_document

        db = SessionLocal()
        doc = register_document(
            db,
            title="Runner Sample Report",
            minio_key=minio_key,
            language="en",
            mime_type="application/pdf",
            file_size_bytes=len(file_bytes),
        )
        doc_id = str(doc.doc_id)
        db.close()
        steps.append({"name": "extract", "duration_ms": _ms(t0), "records_out": 1})
    except Exception as exc:
        errors.append(f"extract/register: {exc}")
        steps.append({"name": "extract", "duration_ms": _ms(t0), "records_out": 0})

    # ------------------------------------------------------------------ #
    # Step 3 — chunk (extract text from PDF bytes)                        #
    # ------------------------------------------------------------------ #
    t0 = time.time()
    chunks = []
    try:
        from src.multimodal.documents.pdf_extractor import extract_chunks_from_pdf

        chunks = extract_chunks_from_pdf(file_bytes, minio_key)
        steps.append({"name": "chunk", "duration_ms": _ms(t0), "records_out": len(chunks)})
    except Exception as exc:
        errors.append(f"chunk: {exc}")
        steps.append({"name": "chunk", "duration_ms": _ms(t0), "records_out": 0})

    # ------------------------------------------------------------------ #
    # Step 4 — embed                                                       #
    # ------------------------------------------------------------------ #
    t0 = time.time()
    embeddings = []
    if chunks:
        try:
            from src.services.embeddings.embedder import embed_texts

            texts = [c.text for c in chunks if c.text]
            embeddings = embed_texts(texts)
            models_used["embedding"] = os.environ.get(
                "EMBEDDING_MODEL", "paraphrase-multilingual-MiniLM-L12-v2"
            )
            steps.append({"name": "embed", "duration_ms": _ms(t0), "records_out": len(embeddings)})
        except Exception as exc:
            errors.append(f"embed: {exc}")
            steps.append({"name": "embed", "duration_ms": _ms(t0), "records_out": 0})
    else:
        steps.append({"name": "embed", "duration_ms": 0, "records_out": 0})

    # ------------------------------------------------------------------ #
    # Step 5 — insert into Milvus                                         #
    # ------------------------------------------------------------------ #
    t0 = time.time()
    if embeddings and doc_id:
        try:
            from src.data.vector_store.milvus_adapter import connect as milvus_connect, insert_embeddings

            milvus_connect()
            chunks_with_emb = [
                {"chunk_id": c.chunk_id, "doc_id": c.doc_id, "page_num": c.page_num, "source": c.source, "text": c.text, "embedding": emb}
                for c, emb in zip(chunks, embeddings)
            ]
            insert_embeddings(chunks_data=chunks_with_emb)
            steps.append({"name": "index_milvus", "duration_ms": _ms(t0), "records_out": len(chunks_with_emb)})
        except Exception as exc:
            errors.append(f"index_milvus: {exc}")
            steps.append({"name": "index_milvus", "duration_ms": _ms(t0), "records_out": 0})
    else:
        steps.append({"name": "index_milvus", "duration_ms": 0, "records_out": 0})

    # ------------------------------------------------------------------ #
    # Step 6 — index into Elasticsearch                                   #
    # ------------------------------------------------------------------ #
    t0 = time.time()
    if chunks and doc_id:
        try:
            from src.data.search.elasticsearch_adapter import index_chunks

            chunks_data = [
                {"chunk_id": c.chunk_id, "doc_id": c.doc_id, "page_num": c.page_num, "source": c.source, "text": c.text}
                for c in chunks
            ]
            index_chunks(chunks_data=chunks_data)
            count = len(chunks_data)
            steps.append({"name": "index_es", "duration_ms": _ms(t0), "records_out": count})
        except Exception as exc:
            errors.append(f"index_es: {exc}")
            steps.append({"name": "index_es", "duration_ms": _ms(t0), "records_out": 0})
    else:
        steps.append({"name": "index_es", "duration_ms": 0, "records_out": 0})

    overall_status = "passed" if not errors else "partial" if steps else "failed"
    sample_output = chunks[0].text if chunks else ""

    return {
        "module": "document_ingestion",
        "status": overall_status,
        "input": input_info,
        "steps": steps,
        "models_used": models_used,
        "sample_output": sample_output[:300] if sample_output else "",
        "errors": errors,
    }


def main():
    DOCS_DATA.mkdir(exist_ok=True)
    print("runner_ingestion: starting end-to-end workflow...")
    result = run_ingestion_workflow()
    output = {
        "environment": os.environ.get("ENV", "dev"),
        "captured_at": datetime.now(timezone.utc).isoformat(),
        **result,
    }
    OUTPUT.write_text(json.dumps(output, indent=2, default=str))
    status = result["status"].upper()
    step_summary = ", ".join(
        f"{s['name']}={s['records_out']}" for s in result["steps"]
    )
    print(f"runner_ingestion: {status} — {step_summary} → {OUTPUT}")
    if result["errors"]:
        for err in result["errors"]:
            print(f"  ⚠  {err}", file=sys.stderr)


if __name__ == "__main__":
    main()
