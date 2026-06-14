"""Batch enrichment — one task at a time across all documents.

Stages (each commits to Postgres before moving on):
  1. Download + extract text from all documents
  2. LLM classification  → doc_type, sensitivity_level
  3. KeyBERT keywords    → keywords[]
  4. GLiNER entities     → entities[]
  5. LLM summarisation   → brief_summary
  6. Embed + index       → Milvus + Elasticsearch
  7. Compliance tagging  → DocumentRetention
"""
import os, sys, logging
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from dotenv import load_dotenv
load_dotenv()

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s %(levelname)-8s — %(message)s",
    datefmt="%H:%M:%S",
)
logger = logging.getLogger(__name__)

from datetime import datetime, timezone
from minio import Minio
from src.data.relational.database import SessionLocal
from src.data.relational.models import Document
from src.services.elibrary.analyser import (
    _classify, _summarise, compute_content_hash,
)
from src.services.elibrary.compliance_tagger import tag_document_safe

MINIO_ENDPOINT   = os.getenv("MINIO_ENDPOINT",      "localhost:9000")
MINIO_ACCESS_KEY = os.getenv("MINIO_ROOT_USER",     "admin")
MINIO_SECRET_KEY = os.getenv("MINIO_ROOT_PASSWORD", "devpassword123")
MINIO_BUCKET     = os.getenv("MINIO_BUCKET",        "enterprise-ai-docs")


def _minio():
    return Minio(MINIO_ENDPOINT, access_key=MINIO_ACCESS_KEY,
                 secret_key=MINIO_SECRET_KEY, secure=False)


def _now():
    return datetime.now(timezone.utc)


# ─────────────────────────────────────────────────────────────────────────────
# Stage 1: Download + extract
# ─────────────────────────────────────────────────────────────────────────────

def stage_extract(docs: list) -> dict:
    """Returns {doc_id: {minio_key, title, ext, chunk_texts, full_text}}"""
    client = _minio()
    result = {}
    total = len(docs)

    for i, doc in enumerate(docs, 1):
        print(f"\n  [{i}/{total}] {doc.title}")
        try:
            response = client.get_object(MINIO_BUCKET, doc.minio_key)
            file_bytes = response.read()
            response.close(); response.release_conn()

            ext = doc.minio_key.rsplit(".", 1)[-1].lower()
            if ext == "xlsx":
                from src.multimodal.documents.excel_extractor import extract_chunks_from_excel
                chunks = extract_chunks_from_excel(file_bytes, doc.minio_key)
            else:
                from src.multimodal.documents.pdf_extractor import extract_chunks_from_pdf
                chunks = extract_chunks_from_pdf(file_bytes, doc.minio_key)

            chunk_texts = [c.text for c in chunks]
            full_text   = " ".join(chunk_texts)

            # Spreadsheet numeric profile
            numeric_profile = None
            if ext == "xlsx":
                from src.services.elibrary.spreadsheet_profiler import profile_excel
                numeric_profile = profile_excel(file_bytes, doc.title)

            result[doc.doc_id] = {
                "minio_key":       doc.minio_key,
                "title":           doc.title,
                "ext":             ext,
                "chunk_texts":     chunk_texts,
                "full_text":       full_text,
                "numeric_profile": numeric_profile,
                "file_bytes":      file_bytes,
            }
            print(f"       extracted {len(chunks)} chunks, {len(full_text):,} chars")
        except Exception as e:
            print(f"       ERROR: {e}")

    return result


# ─────────────────────────────────────────────────────────────────────────────
# Stage 2: LLM classification
# ─────────────────────────────────────────────────────────────────────────────

def stage_classify(docs: list, extracted: dict, db) -> None:
    total = len(docs)
    for i, doc in enumerate(docs, 1):
        data = extracted.get(doc.doc_id)
        if not data:
            continue
        print(f"\n  [{i}/{total}] {doc.title}")
        try:
            if data["ext"] == "xlsx":
                doc.doc_type          = "spreadsheet"
                doc.sensitivity_level = "internal"
                print(f"       spreadsheet fast-path → doc_type=spreadsheet")
            else:
                cls = _classify(data["full_text"], data["title"])
                doc.doc_type          = cls.get("doc_type",          "other")
                doc.sensitivity_level = cls.get("sensitivity_level", "internal")
                print(f"       doc_type={doc.doc_type}, sensitivity={doc.sensitivity_level}")
            doc.updated_at = _now()
        except Exception as e:
            print(f"       ERROR: {e}")
    db.commit()
    print("\n  ✓ Classification committed to Postgres.")


# ─────────────────────────────────────────────────────────────────────────────
# Stage 3: KeyBERT keywords
# ─────────────────────────────────────────────────────────────────────────────

def stage_keywords(docs: list, extracted: dict, db) -> None:
    from src.services.elibrary.keyword_extractor import extract_keywords, _get_model
    print("  Loading KeyBERT model...")
    _get_model()
    print("  KeyBERT ready.\n")

    total = len(docs)
    for i, doc in enumerate(docs, 1):
        data = extracted.get(doc.doc_id)
        if not data:
            continue
        print(f"  [{i}/{total}] {doc.title}", end=" ... ", flush=True)
        try:
            if data["ext"] == "xlsx" and data["numeric_profile"]:
                from src.services.elibrary.analyser import _keywords_from_profile
                kw = _keywords_from_profile(data["numeric_profile"])
            else:
                kw = extract_keywords(data["full_text"])
            doc.keywords   = kw
            doc.updated_at = _now()
            print(f"{len(kw)} keywords")
        except Exception as e:
            print(f"ERROR: {e}")
    db.commit()
    print("\n  ✓ Keywords committed to Postgres.")


# ─────────────────────────────────────────────────────────────────────────────
# Stage 4: GLiNER entities
# ─────────────────────────────────────────────────────────────────────────────

def stage_entities(docs: list, extracted: dict, db) -> None:
    from src.services.elibrary.entity_extractor import extract_entities, _get_model
    print("  Loading GLiNER model...")
    _get_model()
    print("  GLiNER ready.\n")

    total = len(docs)
    for i, doc in enumerate(docs, 1):
        data = extracted.get(doc.doc_id)
        if not data:
            continue
        text = data["numeric_profile"] or data["full_text"]
        print(f"  [{i}/{total}] {doc.title}", end=" ... ", flush=True)
        try:
            ents = extract_entities(text)
            doc.entities   = ents
            doc.updated_at = _now()
            print(f"{len(ents)} entities")
        except Exception as e:
            print(f"ERROR: {e}")
    db.commit()
    print("\n  ✓ Entities committed to Postgres.")


# ─────────────────────────────────────────────────────────────────────────────
# Stage 5: LLM summarisation
# ─────────────────────────────────────────────────────────────────────────────

def stage_summarise(docs: list, extracted: dict, db) -> None:
    total = len(docs)
    for i, doc in enumerate(docs, 1):
        data = extracted.get(doc.doc_id)
        if not data:
            continue
        print(f"\n  [{i}/{total}] {doc.title}")
        try:
            summary = _summarise(
                data["full_text"],
                data["title"],
                numeric_profile=data["numeric_profile"],
            )
            doc.brief_summary  = summary
            doc.content_hash   = compute_content_hash(data["full_text"])
            doc.updated_at     = _now()
            print(f"       summary={'yes (' + str(len(summary)) + ' chars)' if summary else 'NO'}")
        except Exception as e:
            print(f"       ERROR: {e}")
    db.commit()
    print("\n  ✓ Summaries committed to Postgres.")


# ─────────────────────────────────────────────────────────────────────────────
# Stage 6: Embed + index (Milvus + Elasticsearch)
# ─────────────────────────────────────────────────────────────────────────────

def stage_embed_index(docs: list, extracted: dict) -> None:
    from src.data.vector_store.milvus_adapter import connect as milvus_connect, insert_embeddings
    from src.data.search.elasticsearch_adapter import index_chunks
    from src.services.embeddings.embedder import embed_texts

    milvus_connect()
    total = len(docs)

    for i, doc in enumerate(docs, 1):
        data = extracted.get(doc.doc_id)
        if not data or not data["chunk_texts"]:
            continue
        print(f"  [{i}/{total}] {doc.title}", end=" ... ", flush=True)
        try:
            from src.multimodal.documents.pdf_extractor import extract_chunks_from_pdf
            from src.multimodal.documents.excel_extractor import extract_chunks_from_excel
            ext = data["ext"]
            if ext == "xlsx":
                chunks = extract_chunks_from_excel(data["file_bytes"], data["minio_key"])
            else:
                chunks = extract_chunks_from_pdf(data["file_bytes"], data["minio_key"])

            texts      = [c.text for c in chunks]
            embeddings = embed_texts(texts)

            chunks_data = [
                {
                    "chunk_id":  c.chunk_id,
                    "doc_id":    c.doc_id,
                    "page_num":  c.page_num,
                    "source":    c.source,
                    "text":      c.text,
                    "embedding": embeddings[j],
                }
                for j, c in enumerate(chunks)
            ]
            insert_embeddings(chunks_data)
            index_chunks(chunks_data)
            print(f"{len(chunks_data)} chunks indexed")
        except Exception as e:
            print(f"ERROR: {e}")

    print("\n  ✓ Embeddings pushed to Milvus + Elasticsearch.")


# ─────────────────────────────────────────────────────────────────────────────
# Stage 7: Compliance tagging
# ─────────────────────────────────────────────────────────────────────────────

def stage_compliance(docs: list, db) -> None:
    total = len(docs)
    for i, doc in enumerate(docs, 1):
        print(f"  [{i}/{total}] {doc.title}", end=" ... ", flush=True)
        try:
            tag_document_safe(db, doc.doc_id, doc.doc_type, doc.sensitivity_level)
            print("tagged")
        except Exception as e:
            print(f"ERROR: {e}")
    db.commit()
    print("\n  ✓ Compliance tagging committed to Postgres.")


# ─────────────────────────────────────────────────────────────────────────────
# Main
# ─────────────────────────────────────────────────────────────────────────────

if __name__ == "__main__":
    db   = SessionLocal()
    docs = db.query(Document).filter(Document.minio_key != None).all()
    print(f"Found {len(docs)} documents.\n")

    sep = "─" * 60

    print(sep)
    print("STAGE 1 / 7 — Extract text")
    print(sep)
    extracted = stage_extract(docs)
    print(f"\n  ✓ Extracted {len(extracted)}/{len(docs)} documents.\n")

    print(sep)
    print("STAGE 2 / 7 — LLM Classification")
    print(sep)
    stage_classify(docs, extracted, db)

    print(sep)
    print("STAGE 3 / 7 — KeyBERT Keywords")
    print(sep)
    stage_keywords(docs, extracted, db)

    print(sep)
    print("STAGE 4 / 7 — GLiNER Entities")
    print(sep)
    stage_entities(docs, extracted, db)

    print(sep)
    print("STAGE 5 / 7 — LLM Summarisation")
    print(sep)
    stage_summarise(docs, extracted, db)

    print(sep)
    print("STAGE 6 / 7 — Embed + Index")
    print(sep)
    stage_embed_index(docs, extracted)

    print(sep)
    print("STAGE 7 / 7 — Compliance Tagging")
    print(sep)
    stage_compliance(docs, db)

    db.close()
    print(f"\n{sep}")
    print("Done. All stages complete.")
    print(sep)
