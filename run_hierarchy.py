#!/usr/bin/env python3
"""Run hierarchical chunking on real documents from data/ folder.

Usage:
    # Grouping only (no LLM)
    python run_hierarchy.py

    # With LLM summarization (requires Ollama running)
    python run_hierarchy.py --summarize
"""

from __future__ import annotations

import argparse
import logging
import time
from pathlib import Path

logging.basicConfig(level=logging.INFO, format="%(levelname)s %(name)s: %(message)s")
logger = logging.getLogger(__name__)

DATA_DIR = Path(__file__).parent / "data"


def main():
    parser = argparse.ArgumentParser(description="Hierarchical chunking on real documents")
    parser.add_argument("--data-dir", type=str, default=str(DATA_DIR))
    parser.add_argument("--summarize", action="store_true", help="Enable LLM summarization")
    parser.add_argument("--file", type=str, default=None, help="Process a single file")
    args = parser.parse_args()

    from src.services.chunking.adapter import extract_to_document
    from src.services.chunking.hierarchy import build_hierarchy
    from src.services.chunking.orchestrator import ChunkingOrchestrator
    from src.observability.batch_metrics import configure_batch_metrics

    batch_metrics = configure_batch_metrics("run_hierarchy.py", run_id=f"hierarchy-{int(time.time())}")
    data_dir = Path(args.data_dir)
    if args.file:
        files = [data_dir / args.file] if (data_dir / args.file).exists() else [Path(args.file)]
    else:
        files = sorted(f for f in data_dir.iterdir() if f.suffix.lower() in (".pdf", ".xlsx"))

    if not files:
        logger.error("No files found")
        return

    orchestrator = ChunkingOrchestrator()

    try:
        for f in files:
            logger.info("=" * 70)
            logger.info("Processing: %s", f.name)

            file_bytes = f.read_bytes()
            try:
                document = extract_to_document(f.name, file_bytes)
            except Exception as exc:
                batch_metrics.record_pipeline_document("error")
                logger.warning("Extraction failed: %s", exc)
                continue

            if not document.text.strip():
                batch_metrics.record_pipeline_document("no_text")
                logger.warning("No text — skipping")
                continue

            # Level 1: Micro chunks
            result = orchestrator.process(document)
            print(f"\n{'='*70}")
            print(f"📄 {document.title}")
            print(f"   Type: {document.doc_type.value} | Lang: {document.language} | "
                  f"Strategy: {result.strategy_name}")
            print(f"   Level 1 (Micro): {len(result.chunks)} chunks")

            # Levels 2 & 3: Hierarchy
            t0 = time.perf_counter()
            hierarchy = build_hierarchy(
                result.chunks, document,
                summarize=args.summarize,
            )
            elapsed = (time.perf_counter() - t0) * 1000
            batch_metrics.record_pipeline_document("success")

            print(f"   Level 2 (Sections): {len(hierarchy.section_groups)} groups")
            for g in hierarchy.section_groups:
                summary_preview = ""
                if g.summary:
                    summary_preview = f" → {g.summary[:80]}..."
                print(f"     [{g.label}] {len(g.chunks)} chunks, {g.token_count} tokens{summary_preview}")

            if hierarchy.document_summary:
                print(f"   Level 3 (Document Summary):")
                print(f"     {hierarchy.document_summary[:300]}...")

            print(f"   Hierarchy built in {elapsed:.1f} ms")
    finally:
        batch_metrics.push()


if __name__ == "__main__":
    main()
