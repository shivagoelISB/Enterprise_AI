"""Resume enrichment from Stage 4 (GLiNER entities) after OOM crash.

Runs stages 4-7 only. Stages 1-3 already committed to Postgres.
GLiNER max chars lowered to 2000 to prevent OOM.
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

from src.data.relational.database import SessionLocal
from src.data.relational.models import Document

# Import the stage functions from the main rerun script
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__))))
from rerun_failed_enrichment import (
    stage_extract,
    stage_entities,
    stage_summarise,
    stage_embed_index,
    stage_compliance,
)

if __name__ == "__main__":
    db   = SessionLocal()
    docs = db.query(Document).filter(Document.minio_key != None).all()
    print(f"Found {len(docs)} documents.\n")

    sep = "─" * 60

    print(sep)
    print("Re-extracting text for stages 4-7...")
    print(sep)
    extracted = stage_extract(docs)
    print(f"\n  ✓ Extracted {len(extracted)}/{len(docs)} documents.\n")

    print(sep)
    print("STAGE 4 / 7 — GLiNER Entities  (max 2000 chars)")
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
    print("Done. Stages 4-7 complete.")
    print(sep)
