#!/usr/bin/env python3
"""CLI entrypoint — chunk a single document or run the benchmark dataset.

Usage:
    # Chunk a file (reads raw text, auto-detects doc type)
    python run_chunking.py --file path/to/doc.pdf --doc-type policy

    # Run the built-in benchmark dataset and print results
    python run_chunking.py --benchmark
"""

from __future__ import annotations

import argparse
import json
import logging
import sys
import time
from pathlib import Path

logging.basicConfig(level=logging.INFO, format="%(levelname)s %(name)s: %(message)s")
logger = logging.getLogger(__name__)


def main():
    parser = argparse.ArgumentParser(description="Enterprise AI chunking CLI")
    parser.add_argument("--file", type=str, help="Path to a text file to chunk")
    parser.add_argument("--doc-type", type=str, default="report",
                        help="Document type (policy, contract, report, memo, transcript, spreadsheet, slides)")
    parser.add_argument("--source-type", type=str, default="txt",
                        help="Source type (pdf, docx, xlsx, pptx, txt, transcript)")
    parser.add_argument("--strategy", type=str, default=None,
                        help="Force a specific chunking strategy (legal, report, etc.)")
    parser.add_argument("--benchmark", action="store_true",
                        help="Run chunking on the built-in benchmark dataset")
    parser.add_argument("--max-tokens", type=int, default=None)
    parser.add_argument("--output", type=str, default=None, help="Output JSON path")
    args = parser.parse_args()

    from src.services.chunking.models import DocType, Document, SourceType
    from src.services.chunking.orchestrator import ChunkingOrchestrator
    from src.observability.batch_metrics import configure_batch_metrics

    batch_metrics = configure_batch_metrics("run_chunking.py", run_id=f"chunking-{int(time.time())}")
    if args.benchmark:
        try:
            _run_benchmark(args, batch_metrics)
        finally:
            batch_metrics.push()
        return

    if not args.file:
        parser.print_help()
        sys.exit(1)

    try:
        text = Path(args.file).read_text(encoding="utf-8")

        from src.services.chunking.utils import detect_language
        doc = Document(
            doc_id=Path(args.file).stem,
            source_type=SourceType(args.source_type),
            doc_type=DocType(args.doc_type),
            title=Path(args.file).name,
            language=detect_language(text),
            text=text,
        )

        orchestrator = ChunkingOrchestrator()
        result = orchestrator.process(doc, strategy_name=args.strategy)
        batch_metrics.record_evaluation_item(f"chunking_{result.strategy_name}", "success")
    except Exception:
        batch_metrics.record_evaluation_item("chunking", "error")
        raise
    finally:
        batch_metrics.push()

    print(f"\nStrategy: {result.strategy_name}")
    print(f"Chunks:   {len(result.chunks)}")
    print(f"Time:     {result.elapsed_ms:.1f} ms")
    print(f"Valid:    {result.validation.passed}")

    for i, c in enumerate(result.chunks[:5]):
        print(f"\n--- Chunk {i} ({c.token_count} tokens, {c.language}) ---")
        print(c.text[:200])

    if args.output:
        data = [
            {
                "chunk_id": c.chunk_id,
                "doc_id": c.doc_id,
                "chunk_type": c.chunk_type.value,
                "text": c.text,
                "token_count": c.token_count,
                "language": c.language,
                "section_title": c.section_title,
                "clause_id": c.clause_id,
                "page_no": c.page_no,
                "speaker": c.speaker,
                "sheet_name": c.sheet_name,
                "slide_no": c.slide_no,
            }
            for c in result.chunks
        ]
        Path(args.output).write_text(json.dumps(data, indent=2, ensure_ascii=False))
        print(f"\nChunks written to {args.output}")


def _run_benchmark(args, batch_metrics):
    from src.services.chunking.orchestrator import ChunkingOrchestrator
    from src.services.evaluation.benchmark import build_benchmark_dataset

    benchmarks = build_benchmark_dataset()
    orchestrator = ChunkingOrchestrator()

    for bench in benchmarks:
        try:
            result = orchestrator.process(bench.document)
            batch_metrics.record_evaluation_item(f"chunking_{result.strategy_name}", "success")
        except Exception:
            batch_metrics.record_evaluation_item("chunking_benchmark", "error")
            raise
        print(f"\n{'='*60}")
        print(f"Doc: {bench.document.title} ({bench.document.doc_type.value})")
        print(f"Strategy: {result.strategy_name} | Chunks: {len(result.chunks)} | "
              f"Time: {result.elapsed_ms:.1f} ms | Valid: {result.validation.passed}")
        for c in result.chunks[:3]:
            print(f"  [{c.chunk_type.value}] {c.text[:80]}...")


if __name__ == "__main__":
    main()
