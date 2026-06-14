"""Celery tasks for the document ingestion pipeline."""

import json
import logging
import os
import re
import subprocess

from src.services.tasks import celery_app
from src.services.pipeline.document_pipeline import run_pipeline

logger = logging.getLogger(__name__)

EVALS_DIR = os.path.join(os.path.dirname(__file__), "..", "..", "..", "evals")
EVAL_RESULTS_PATH = os.path.join(EVALS_DIR, "results", "output.json")
EVAL_TIMEOUT_SEC = int(os.getenv("EVAL_TIMEOUT_SEC", "1800"))  # 30 min default
RUN_EVALS_AFTER_PIPELINE = os.getenv("RUN_EVALS_AFTER_PIPELINE", "false").lower() == "true"

ANSI_RE = re.compile(r"\x1b\[[0-9;]*[a-zA-Z]")
# promptfoo emits progress lines like:  [3/30] [PASS] description...
# Also matches when the verdict bracket is missing.
TEST_RESULT_RE = re.compile(r"\[(\d+)/(\d+)\][^\[\n]*?(?:\[(PASS|FAIL|ERROR)\])?", re.IGNORECASE)
LOG_TAIL_LINES = 12


def _pipeline_context(
    *,
    bucket: str,
    clean: bool,
    prefix: str | None,
    limit: int | None,
    results: list,
) -> dict:
    successful = sum(1 for row in results if row.get("doc_id") and row.get("chunks", 0) > 0)
    no_chunks = sum(1 for row in results if not row.get("chunks"))
    return {
        "entrypoint": "celery:pipeline.process_documents",
        "bucket": bucket,
        "prefix": prefix,
        "limit": limit,
        "clean": clean,
        "processed_document_count": len(results),
        "successful_document_count": successful,
        "failed_or_no_chunk_count": no_chunks,
    }


@celery_app.task(name="pipeline.process_documents", bind=True, max_retries=3)
def process_documents_task(
    self,
    bucket: str = "enterprise-ai-docs",
    clean: bool = False,
    prefix: str | None = None,
    limit: int | None = None,
) -> list:
    """Celery task to run the full document ingestion pipeline.

    Args:
        bucket: MinIO bucket to process.
        clean:  Drop and recreate indexes before ingesting.
        prefix: Optional MinIO folder/prefix to process.
        limit:  Optional maximum number of documents to process.
    """
    try:
        result = run_pipeline(bucket=bucket, clean=clean, prefix=prefix, limit=limit)
        if RUN_EVALS_AFTER_PIPELINE:
            run_evals_task.delay(
                pipeline_context=_pipeline_context(
                    bucket=bucket,
                    clean=clean,
                    prefix=prefix,
                    limit=limit,
                    results=result,
                )
            )
        return result
    except Exception as exc:
        raise self.retry(exc=exc, countdown=30)


def list_available_eval_tests() -> list[dict]:
    """Return all tests defined in rag_tests.yaml as {idx, description, question, judged}.

    `judged` is True when the test has both a `metadata.ground_truth` and at
    least one `llm-rubric` assertion — i.e. it goes through the LLM-as-judge path.
    """
    import yaml
    path = os.path.join(os.path.abspath(EVALS_DIR), "datasets", "rag_tests.yaml")
    try:
        with open(path, "r", encoding="utf-8") as f:
            data = yaml.safe_load(f) or []
    except Exception as exc:
        logger.warning("Failed to read rag_tests.yaml: %s", exc)
        return []
    out = []
    for i, t in enumerate(data, start=1):
        if not isinstance(t, dict):
            continue
        has_gt = bool((t.get("metadata") or {}).get("ground_truth"))
        has_rubric = any(
            isinstance(a, dict) and a.get("type") == "llm-rubric"
            for a in (t.get("assert") or [])
        )
        out.append({
            "idx": i,
            "description": t.get("description") or f"Test {i}",
            "question": (t.get("vars") or {}).get("question"),
            "judged": has_gt and has_rubric,
        })
    return out


def _build_run_config(evals_dir: str, indices: list[int] | None, task_id: str) -> tuple[str, list[str], list[dict]]:
    """Return (config_filename, cleanup_paths, selected_tests).

    When indices is None or empty: use the default config and read all tests.
    When indices is given: write a filtered tests YAML + a temp config pointing at it.
    """
    import yaml
    tests_path = os.path.join(evals_dir, "datasets", "rag_tests.yaml")
    with open(tests_path, "r", encoding="utf-8") as f:
        all_tests = yaml.safe_load(f) or []

    if not indices:
        selected = [
            {"idx": i, "description": (t.get("description") if isinstance(t, dict) else f"Test {i}") or f"Test {i}"}
            for i, t in enumerate(all_tests, start=1)
        ]
        return ("promptfooconfig.yaml", [], selected)

    chosen_idx = sorted({int(i) for i in indices if 1 <= int(i) <= len(all_tests)})
    if not chosen_idx:
        raise ValueError("No valid test indices provided")

    filtered_tests = [all_tests[i - 1] for i in chosen_idx]
    filtered_tests_rel = f"datasets/_filtered_{task_id}.yaml"
    filtered_tests_abs = os.path.join(evals_dir, filtered_tests_rel)
    with open(filtered_tests_abs, "w", encoding="utf-8") as f:
        yaml.safe_dump(filtered_tests, f, allow_unicode=True, sort_keys=False)

    with open(os.path.join(evals_dir, "promptfooconfig.yaml"), "r", encoding="utf-8") as f:
        cfg = yaml.safe_load(f)
    cfg["tests"] = f"file://{filtered_tests_rel}"
    config_name = f"_promptfooconfig_{task_id}.yaml"
    config_abs = os.path.join(evals_dir, config_name)
    with open(config_abs, "w", encoding="utf-8") as f:
        yaml.safe_dump(cfg, f, allow_unicode=True, sort_keys=False)

    selected = [
        {
            "idx": idx,
            "description": (filtered_tests[pos].get("description") if isinstance(filtered_tests[pos], dict) else f"Test {idx}") or f"Test {idx}",
        }
        for pos, idx in enumerate(chosen_idx)
    ]
    return (config_name, [filtered_tests_abs, config_abs], selected)


@celery_app.task(
    name="pipeline.run_evals",
    bind=True,
    time_limit=EVAL_TIMEOUT_SEC + 120,
    soft_time_limit=EVAL_TIMEOUT_SEC,
)
def run_evals_task(self, test_indices: list[int] | None = None) -> dict:
    """Run promptfoo evals, streaming progress to Celery state, and return a parsed summary.

    Args:
        test_indices: optional 1-based indices into rag_tests.yaml. When omitted, runs all tests.
    """
    logger.info("Running promptfoo evals (timeout=%ss, indices=%s)...", EVAL_TIMEOUT_SEC, test_indices)
    evals_dir = os.path.abspath(EVALS_DIR)

    try:
        config_name, cleanup_paths, selected_tests = _build_run_config(evals_dir, test_indices, self.request.id)
    except Exception as exc:
        logger.exception("Failed to build run config")
        return {"status": "error", "summary": None, "tests": [], "error": str(exc)}

    # tests_progress is the canonical per-test status the frontend renders.
    # status: pending | running | passed | failed | errored
    tests_progress: list[dict] = [
        {"idx": t["idx"], "description": t["description"], "status": "pending", "latency_ms": None}
        for t in selected_tests
    ]
    log_tail: list[str] = []
    current = 0
    total = len(tests_progress)
    pass_count = 0
    fail_count = 0
    error_count = 0

    def _publish(phase: str) -> None:
        self.update_state(
            state="PROGRESS",
            meta={
                "phase": phase,
                "current": current,
                "total": total,
                "pass_count": pass_count,
                "fail_count": fail_count,
                "error_count": error_count,
                "log_tail": list(log_tail),
                "tests_progress": list(tests_progress),
            },
        )

    _publish("starting")

    proc = None
    try:
        try:
            proc = subprocess.Popen(
                ["promptfoo", "eval", "--config", config_name, "--no-progress-bar", "--verbose"],
                cwd=evals_dir,
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                text=True,
                bufsize=1,
            )
        except FileNotFoundError:
            logger.error("promptfoo binary not found — is Node/npm installed in the worker image?")
            return {"status": "error", "summary": None, "tests": [], "error": "promptfoo not installed"}

        seen_positions: set[int] = set()
        # Mark first test as running so the UI shows activity even before any verdict lands.
        if tests_progress:
            tests_progress[0]["status"] = "running"
            _publish("running")

        assert proc.stdout is not None
        for raw in proc.stdout:
            line = ANSI_RE.sub("", raw).rstrip()
            if not line:
                continue
            log_tail.append(line)
            if len(log_tail) > LOG_TAIL_LINES:
                log_tail = log_tail[-LOG_TAIL_LINES:]

            match = TEST_RESULT_RE.search(line)
            if match:
                pos = int(match.group(1))  # 1-based position in this run
                total = max(total, int(match.group(2)))
                verdict = (match.group(3) or "").upper()
                # Only count each position once even if promptfoo prints the line twice.
                if pos not in seen_positions and 1 <= pos <= len(tests_progress):
                    seen_positions.add(pos)
                    current = max(current, pos)
                    entry = tests_progress[pos - 1]
                    if verdict == "PASS":
                        entry["status"] = "passed"
                        pass_count += 1
                    elif verdict == "FAIL":
                        entry["status"] = "failed"
                        fail_count += 1
                    elif verdict == "ERROR":
                        entry["status"] = "errored"
                        error_count += 1
                    # The next pending test becomes "running"
                    if pos < len(tests_progress) and tests_progress[pos]["status"] == "pending":
                        tests_progress[pos]["status"] = "running"
                _publish("running")
            else:
                _publish("running")

        proc.wait(timeout=EVAL_TIMEOUT_SEC)
    except subprocess.TimeoutExpired:
        if proc:
            proc.kill()
        logger.error("Promptfoo eval timed out after %ss", EVAL_TIMEOUT_SEC)
        return {"status": "timeout", "summary": None, "tests": list(tests_progress)}
    except Exception as exc:
        if proc and proc.poll() is None:
            proc.kill()
        logger.exception("Eval task error during streaming")
        return {"status": "error", "summary": None, "tests": list(tests_progress), "error": str(exc)}
    finally:
        for p in cleanup_paths:
            try:
                os.remove(p)
            except OSError:
                pass

    summary = _parse_eval_output(EVAL_RESULTS_PATH)
    overall = "passed" if proc and proc.returncode == 0 else "failed"
    logger.info("Promptfoo eval %s — %s", overall, summary.get("summary") if summary else "no summary")

    # Persist run + results to promptfoo_eval_runs / promptfoo_eval_results so the
    # Model Performance frontend (which reads from those tables) sees the run.
    # Without this, the API-triggered eval path produces output.json + a Celery
    # result payload but the DB-backed UI shows nothing.
    try:
        _persist_eval_to_db(
            command=["promptfoo", "eval", "--config", config_name, "--no-progress-bar", "--verbose"],
            output_path=EVAL_RESULTS_PATH,
            return_code=proc.returncode if proc else None,
            stdout="\n".join(log_tail),
            triggered_by="api",
        )
    except Exception:
        logger.exception("Failed to persist eval run to DB (eval itself still succeeded)")

    return {"status": overall, **summary}


def _persist_eval_to_db(
    *,
    command: list[str],
    output_path: str,
    return_code: int | None,
    stdout: str,
    triggered_by: str,
) -> None:
    """Mirror promptfoo_runner.run_promptfoo_eval's DB persistence for the API-triggered path."""
    import uuid
    from pathlib import Path
    from src.services.evaluation.promptfoo_runner import (
        _insert_run, _finish_run, _insert_results,
        _load_results, _summarize_results, _empty_summary,
    )

    # Tables are created by infra/docker/postgres/14_promptfoo_eval_ddl.sql on
    # first DB init (or via `make db-migrate`). Don't try to apply the DDL from
    # the worker container — its image doesn't mount /app/infra.
    run_id = uuid.uuid4()
    out = Path(output_path)

    try:
        results = _load_results(out) if out.exists() else []
        summary = _summarize_results(results) if results else _empty_summary()
        status = "completed" if return_code == 0 and summary.get("failed_tests", 0) == 0 else "failed"
    except Exception as exc:
        results = []
        summary = _empty_summary()
        status = "error"
        stdout = f"{stdout}\nresult load error: {exc}"

    _insert_run(
        run_id=run_id,
        config_path=str(out),
        output_path=str(out),
        command=command,
        pipeline_context={"triggered_by": triggered_by},
        database_url=None,
    )
    _insert_results(run_id, results, None)
    _finish_run(
        run_id=run_id,
        status=status,
        summary=summary,
        return_code=return_code,
        stdout=stdout[-4000:],
        stderr="",
        error_message=None,
        database_url=None,
    )
    logger.info("Persisted promptfoo run %s to DB (status=%s, tests=%d)",
                run_id, status, len(results))


def _parse_eval_output(path: str) -> dict:
    """Read promptfoo's output.json and reduce to a frontend-friendly shape."""
    if not os.path.exists(path):
        return {"summary": None, "tests": [], "error": "output.json not produced"}
    try:
        with open(path, "r", encoding="utf-8") as f:
            data = json.load(f)
    except Exception as exc:
        return {"summary": None, "tests": [], "error": f"failed to parse output.json: {exc}"}

    results = data.get("results", {}) or {}
    prompts = results.get("prompts") or []
    metrics = (prompts[0].get("metrics") if prompts else {}) or {}
    summary = {
        "eval_id": data.get("evalId"),
        "timestamp": results.get("timestamp"),
        "test_pass_count": metrics.get("testPassCount", 0),
        "test_fail_count": metrics.get("testFailCount", 0),
        "test_error_count": metrics.get("testErrorCount", 0),
        "assert_pass_count": metrics.get("assertPassCount", 0),
        "assert_fail_count": metrics.get("assertFailCount", 0),
        "total_latency_ms": metrics.get("totalLatencyMs", 0),
    }

    tests = []
    for row in results.get("results") or []:
        grading = row.get("gradingResult") or {}
        response = row.get("response") or {}
        output = response.get("output") if isinstance(response, dict) else None
        answer = output.get("answer") if isinstance(output, dict) else None
        sources = output.get("sources") if isinstance(output, dict) else []
        tests.append({
            "test_idx": row.get("testIdx"),
            "description": (row.get("testCase") or {}).get("description"),
            "question": (row.get("vars") or {}).get("question"),
            "ground_truth": ((row.get("testCase") or {}).get("metadata") or {}).get("ground_truth"),
            "answer": answer,
            "sources": [s.get("doc_id") for s in (sources or []) if isinstance(s, dict)],
            "pass": bool(grading.get("pass")),
            "score": grading.get("score"),
            "reason": grading.get("reason"),
            "latency_ms": row.get("latencyMs"),
            "failure_reason": row.get("failureReason"),
        })

    return {"summary": summary, "tests": tests}
