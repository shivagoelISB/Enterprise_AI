"""Run the document ingestion pipeline locally (outside Celery).

Downloads all PDFs from MinIO, extracts text + OCR, generates embeddings,
pushes vectors to Milvus and keywords to Elasticsearch.

Usage:
    python scripts/run_pipeline.py
    python scripts/run_pipeline.py --bucket my-bucket
    python scripts/run_pipeline.py --prefix evaluation_Ar/contract
    python scripts/run_pipeline.py --limit 5
    python scripts/run_pipeline.py --clean        # drop & recreate indexes first

Via Make:
    make run-pipeline
    make run-pipeline CLEAN=true
"""

import argparse
import logging
import os
import sys
import time

from dotenv import load_dotenv

load_dotenv()

# Allow running from repo root without installing the package
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s %(levelname)-8s %(name)s — %(message)s",
    datefmt="%H:%M:%S",
)

from src.services.pipeline.document_pipeline import run_pipeline  # noqa: E402
from src.observability.batch_metrics import configure_batch_metrics  # noqa: E402


def _pipeline_context(args: argparse.Namespace, results: list[dict]) -> dict:
    successful = sum(1 for row in results if row.get("doc_id") and row.get("chunks", 0) > 0)
    no_chunks = sum(1 for row in results if not row.get("chunks"))
    return {
        "entrypoint": "scripts/run_pipeline.py",
        "bucket": args.bucket,
        "prefix": args.prefix,
        "limit": args.limit,
        "clean": args.clean,
        "processed_document_count": len(results),
        "successful_document_count": successful,
        "failed_or_no_chunk_count": no_chunks,
    }


def main() -> None:
    parser = argparse.ArgumentParser(description="Document ingestion pipeline")
    parser.add_argument(
        "--bucket",
        default=os.getenv("MINIO_BUCKET", "enterprise-ai-docs"),
        help="MinIO bucket to process (default: enterprise-ai-docs)",
    )
    parser.add_argument(
        "--clean",
        action="store_true",
        help="Drop and recreate Milvus collection and ES index before ingesting",
    )
    parser.add_argument(
        "--prefix",
        "--folder",
        dest="prefix",
        default=None,
        help="Optional MinIO folder/prefix to process, e.g. evaluation_Ar/contract",
    )
    parser.add_argument(
        "--limit",
        type=int,
        default=None,
        help="Maximum number of documents to process for quick test runs",
    )
    parser.add_argument(
        "--run-evals",
        action="store_true",
        default=os.getenv("RUN_EVALS_AFTER_PIPELINE", "false").lower() == "true",
        help="Run Promptfoo evaluations after successful ingestion.",
    )
    parser.add_argument(
        "--eval-config",
        default=os.getenv("PROMPTFOO_CONFIG", "evals/promptfooconfig.yaml"),
        help="Promptfoo config path to run after ingestion.",
    )
    parser.add_argument(
        "--eval-api-url",
        default=os.getenv("EVAL_API_URL", "http://localhost:8000"),
        help="API base URL used by the Promptfoo provider.",
    )
    parser.add_argument(
        "--eval-fail-on-failure",
        action="store_true",
        help="Exit nonzero if Promptfoo fails or any eval test fails.",
    )
    args = parser.parse_args()

    batch_metrics = configure_batch_metrics("scripts/run_pipeline.py", run_id=f"pipeline-{int(time.time())}")
    try:
        results = run_pipeline(
            bucket=args.bucket,
            clean=args.clean,
            prefix=args.prefix,
            limit=args.limit,
        )
        for row in results:
            status = "success" if row.get("doc_id") and row.get("chunks", 0) > 0 else "no_chunks"
            batch_metrics.record_pipeline_document(status)
    except Exception:
        batch_metrics.record_pipeline_document("error")
        raise
    finally:
        batch_metrics.push()

    print(f"\n{'='*55}")
    print(f"  Pipeline complete — {len(results)} document(s) processed")
    print(f"{'='*55}")
    for r in results:
        status = f"{r['chunks']} chunks" if r["chunks"] else "NO CHUNKS (check logs)"
        print(f"  {str(r.get('doc_id')):<50} {status}")
    print(f"{'='*55}\n")

    if args.run_evals:
        from src.services.evaluation.promptfoo_runner import run_promptfoo_eval

        eval_result = run_promptfoo_eval(
            config_path=args.eval_config,
            eval_api_url=args.eval_api_url,
            pipeline_context=_pipeline_context(args, results),
            fail_on_failure=args.eval_fail_on_failure,
        )
        print(f"\n{'='*55}")
        print("  Promptfoo evaluation complete")
        print(f"{'='*55}")
        print(f"  Run ID: {eval_result['run_id']}")
        print(f"  Status: {eval_result['status']}")
        print(f"  Tests:  {eval_result['passed_tests']}/{eval_result['total_tests']} passed")
        if eval_result.get("average_score") is not None:
            print(f"  Score:  {eval_result['average_score']:.4f}")
        print(f"  Output: {eval_result['output_path']}")
        print(f"{'='*55}\n")


if __name__ == "__main__":
    main()
