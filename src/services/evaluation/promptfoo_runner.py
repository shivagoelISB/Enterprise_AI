"""Run Promptfoo evaluations and persist quality metrics to PostgreSQL."""

from __future__ import annotations

import json
import logging
import os
import subprocess
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from sqlalchemy import create_engine, text

from src.data.relational.database import DATABASE_URL

logger = logging.getLogger(__name__)

ROOT = Path(__file__).resolve().parents[3]
EVALS_DIR = ROOT / "evals"
DEFAULT_CONFIG = EVALS_DIR / "promptfooconfig.yaml"
DEFAULT_RESULTS_DIR = EVALS_DIR / "results" / "promptfoo"
DEFAULT_PROMPTFOO_VERSION = os.getenv("PROMPTFOO_VERSION", "0.121.5")
DEFAULT_TIMEOUT_SECONDS = int(os.getenv("PROMPTFOO_TIMEOUT_SECONDS", "600"))
_EXCERPT_CHARS = 8000


def run_promptfoo_eval(
    *,
    config_path: str | Path | None = None,
    eval_api_url: str | None = None,
    pipeline_context: dict[str, Any] | None = None,
    fail_on_failure: bool = False,
    database_url: str | None = None,
    timeout_seconds: int = DEFAULT_TIMEOUT_SECONDS,
) -> dict[str, Any]:
    """Run Promptfoo, persist run/results rows, and return a compact summary."""
    ensure_promptfoo_eval_tables(database_url)

    run_id = uuid.uuid4()
    config = _resolve_config(config_path)
    output_path = _output_path(run_id)
    output_path.parent.mkdir(parents=True, exist_ok=True)

    config_arg = str(config.relative_to(EVALS_DIR)) if _is_relative_to(config, EVALS_DIR) else str(config)
    command = _build_promptfoo_command(
        config_arg=config_arg,
        output_arg=str(output_path.relative_to(EVALS_DIR)),
    )
    env = os.environ.copy()
    env["EVAL_API_URL"] = eval_api_url or env.get("EVAL_API_URL", "http://localhost:8000")

    _insert_run(
        run_id=run_id,
        config_path=str(config),
        output_path=str(output_path),
        command=command,
        pipeline_context=pipeline_context or {},
        database_url=database_url,
    )

    started = datetime.now(timezone.utc)
    proc: subprocess.CompletedProcess[str] | None = None
    status = "error"
    error_message = None
    results: list[dict[str, Any]] = []
    summary = _empty_summary()

    try:
        logger.info("Running Promptfoo eval: %s", " ".join(command))
        proc = subprocess.run(
            command,
            cwd=str(EVALS_DIR),
            env=env,
            capture_output=True,
            text=True,
            timeout=timeout_seconds,
        )
        results = _load_results(output_path)
        summary = _summarize_results(results)
        status = "completed" if proc.returncode == 0 and summary["failed_tests"] == 0 else "failed"
        if proc.returncode != 0 and not results:
            error_message = _excerpt(proc.stderr or proc.stdout)
    except subprocess.TimeoutExpired as exc:
        error_message = f"Promptfoo timed out after {timeout_seconds}s"
        proc = _timeout_completed_process(command, exc)
        status = "error"
    except Exception as exc:
        error_message = str(exc)
        status = "error"
        logger.exception("Promptfoo eval failed")

    completed = datetime.now(timezone.utc)
    _insert_results(run_id, results, database_url)
    _finish_run(
        run_id=run_id,
        status=status,
        summary=summary,
        return_code=proc.returncode if proc else None,
        stdout=proc.stdout if proc else "",
        stderr=proc.stderr if proc else "",
        error_message=error_message,
        database_url=database_url,
    )

    elapsed_ms = int((completed - started).total_seconds() * 1000)
    response = {
        "run_id": str(run_id),
        "status": status,
        "output_path": str(output_path),
        "return_code": proc.returncode if proc else None,
        "elapsed_ms": elapsed_ms,
        **summary,
    }
    if error_message:
        response["error_message"] = error_message

    if fail_on_failure and status != "completed":
        raise RuntimeError(f"Promptfoo eval {status}: {error_message or summary}")

    return response


def ensure_promptfoo_eval_tables(database_url: str | None = None) -> None:
    """Create Promptfoo tables/views if migrations have not been applied yet."""
    ddl_path = ROOT / "infra" / "docker" / "postgres" / "14_promptfoo_eval_ddl.sql"
    statement = ddl_path.read_text(encoding="utf-8")
    engine = _engine(database_url)
    with engine.begin() as conn:
        conn.exec_driver_sql(statement)


def _engine(database_url: str | None = None):
    return create_engine(database_url or DATABASE_URL, pool_pre_ping=True)


def _resolve_config(config_path: str | Path | None) -> Path:
    if config_path is None:
        return DEFAULT_CONFIG
    path = Path(config_path)
    if not path.is_absolute():
        path = ROOT / path
    return path.resolve()


def _is_relative_to(path: Path, parent: Path) -> bool:
    try:
        path.relative_to(parent)
        return True
    except ValueError:
        return False


def _output_path(run_id: uuid.UUID) -> Path:
    return DEFAULT_RESULTS_DIR / f"{run_id}.json"


def _build_promptfoo_command(*, config_arg: str, output_arg: str) -> list[str]:
    return [
        "npx",
        f"promptfoo@{DEFAULT_PROMPTFOO_VERSION}",
        "eval",
        "--config",
        config_arg,
        "--output",
        output_arg,
    ]


def _insert_run(
    *,
    run_id: uuid.UUID,
    config_path: str,
    output_path: str,
    command: list[str],
    pipeline_context: dict[str, Any],
    database_url: str | None,
) -> None:
    statement = text(
        """
        INSERT INTO promptfoo_eval_runs (
            run_id, pipeline_context, config_path, output_path, status, command, started_at
        ) VALUES (
            :run_id, CAST(:pipeline_context AS JSONB), :config_path, :output_path,
            'running', :command, now()
        )
        """
    )
    with _engine(database_url).begin() as conn:
        conn.execute(
            statement,
            {
                "run_id": str(run_id),
                "pipeline_context": _json_dumps(pipeline_context),
                "config_path": config_path,
                "output_path": output_path,
                "command": command,
            },
        )


def _finish_run(
    *,
    run_id: uuid.UUID,
    status: str,
    summary: dict[str, Any],
    return_code: int | None,
    stdout: str,
    stderr: str,
    error_message: str | None,
    database_url: str | None,
) -> None:
    statement = text(
        """
        UPDATE promptfoo_eval_runs
        SET status = :status,
            total_tests = :total_tests,
            passed_tests = :passed_tests,
            failed_tests = :failed_tests,
            pass_rate = :pass_rate,
            average_score = :average_score,
            return_code = :return_code,
            stdout_excerpt = :stdout_excerpt,
            stderr_excerpt = :stderr_excerpt,
            error_message = :error_message,
            completed_at = now()
        WHERE run_id = :run_id
        """
    )
    with _engine(database_url).begin() as conn:
        conn.execute(
            statement,
            {
                "run_id": str(run_id),
                "status": status,
                "total_tests": summary["total_tests"],
                "passed_tests": summary["passed_tests"],
                "failed_tests": summary["failed_tests"],
                "pass_rate": summary["pass_rate"],
                "average_score": summary["average_score"],
                "return_code": return_code,
                "stdout_excerpt": _excerpt(stdout),
                "stderr_excerpt": _excerpt(stderr),
                "error_message": error_message,
            },
        )


def _insert_results(run_id: uuid.UUID, results: list[dict[str, Any]], database_url: str | None) -> None:
    if not results:
        return
    statement = text(
        """
        INSERT INTO promptfoo_eval_results (
            run_id, test_index, description, success, score, latency_ms,
            question, top_k, role, chunks_used, source_count, model_name,
            answer_length, output, sources, assertions, assertion_failures,
            error_message
        ) VALUES (
            :run_id, :test_index, :description, :success, :score, :latency_ms,
            :question, :top_k, :role, :chunks_used, :source_count, :model_name,
            :answer_length, CAST(:output AS JSONB), CAST(:sources AS JSONB),
            CAST(:assertions AS JSONB), :assertion_failures, :error_message
        )
        ON CONFLICT (run_id, test_index) DO UPDATE SET
            description = EXCLUDED.description,
            success = EXCLUDED.success,
            score = EXCLUDED.score,
            latency_ms = EXCLUDED.latency_ms,
            question = EXCLUDED.question,
            top_k = EXCLUDED.top_k,
            role = EXCLUDED.role,
            chunks_used = EXCLUDED.chunks_used,
            source_count = EXCLUDED.source_count,
            model_name = EXCLUDED.model_name,
            answer_length = EXCLUDED.answer_length,
            output = EXCLUDED.output,
            sources = EXCLUDED.sources,
            assertions = EXCLUDED.assertions,
            assertion_failures = EXCLUDED.assertion_failures,
            error_message = EXCLUDED.error_message
        """
    )
    rows = [_normalize_result(run_id, index, result) for index, result in enumerate(results)]
    with _engine(database_url).begin() as conn:
        conn.execute(statement, rows)


def _load_results(output_path: Path) -> list[dict[str, Any]]:
    if not output_path.exists():
        return []
    data = json.loads(output_path.read_text(encoding="utf-8"))
    candidates = [
        data.get("results") if isinstance(data, dict) else None,
        data.get("results", {}).get("results") if isinstance(data.get("results"), dict) else None,
        data.get("eval", {}).get("results") if isinstance(data.get("eval"), dict) else None,
    ] if isinstance(data, dict) else [data]
    for candidate in candidates:
        if isinstance(candidate, list):
            return candidate
    return []


def _normalize_result(run_id: uuid.UUID, index: int, result: dict[str, Any]) -> dict[str, Any]:
    test_case = _as_dict(result.get("testCase") or result.get("test_case"))
    vars_data = _as_dict(result.get("vars") or test_case.get("vars"))
    output = _extract_output(result)
    assertions = _extract_assertions(result)
    sources = output.get("sources") if isinstance(output.get("sources"), list) else []
    answer = str(output.get("answer") or output.get("text") or "")
    success = _success_value(result)
    score = _float_value(result.get("score"), _nested(result, "gradingResult", "score"))

    return {
        "run_id": str(run_id),
        "test_index": index,
        "description": result.get("description") or test_case.get("description"),
        "success": success,
        "score": score,
        "latency_ms": _int_value(
            result.get("latencyMs"),
            result.get("latency_ms"),
            _nested(result, "response", "latencyMs"),
        ),
        "question": vars_data.get("question") or output.get("question"),
        "top_k": _int_value(vars_data.get("top_k")),
        "role": vars_data.get("role"),
        "chunks_used": _int_value(output.get("chunks_used")),
        "source_count": len(sources),
        "model_name": output.get("model"),
        "answer_length": len(answer),
        "output": _json_dumps(output),
        "sources": _json_dumps(sources),
        "assertions": _json_dumps(assertions),
        "assertion_failures": _count_assertion_failures(assertions),
        "error_message": _error_message(result),
    }


def _extract_output(result: dict[str, Any]) -> dict[str, Any]:
    for value in (
        _nested(result, "response", "output"),
        result.get("output"),
        _nested(result, "providerResponse", "output"),
        result.get("response"),
    ):
        if isinstance(value, dict):
            if isinstance(value.get("output"), dict):
                return value["output"]
            return value
    return {}


def _extract_assertions(result: dict[str, Any]) -> list[Any]:
    for value in (
        result.get("assertions"),
        _nested(result, "gradingResult", "componentResults"),
        _nested(result, "gradingResult", "assertions"),
    ):
        if isinstance(value, list):
            return value
    return []


def _success_value(result: dict[str, Any]) -> bool:
    for value in (
        result.get("success"),
        result.get("passed"),
        _nested(result, "gradingResult", "pass"),
    ):
        if value is not None:
            return bool(value)
    error = _error_message(result)
    return not bool(error)


def _error_message(result: dict[str, Any]) -> str | None:
    for value in (
        result.get("error"),
        result.get("failureReason"),
        result.get("failure_reason"),
        _nested(result, "response", "error"),
    ):
        if value:
            return str(value)
    return None


def _summarize_results(results: list[dict[str, Any]]) -> dict[str, Any]:
    if not results:
        return _empty_summary()
    normalized = [_normalize_result(uuid.uuid4(), index, result) for index, result in enumerate(results)]
    total = len(normalized)
    passed = sum(1 for row in normalized if row["success"])
    scores = [row["score"] for row in normalized if row["score"] is not None]
    return {
        "total_tests": total,
        "passed_tests": passed,
        "failed_tests": total - passed,
        "pass_rate": passed / total if total else None,
        "average_score": sum(scores) / len(scores) if scores else None,
    }


def _empty_summary() -> dict[str, Any]:
    return {
        "total_tests": 0,
        "passed_tests": 0,
        "failed_tests": 0,
        "pass_rate": None,
        "average_score": None,
    }


def _count_assertion_failures(assertions: list[Any]) -> int:
    failures = 0
    for assertion in assertions:
        if not isinstance(assertion, dict):
            continue
        value = assertion.get("pass")
        if value is None:
            value = assertion.get("success")
        if value is False:
            failures += 1
    return failures


def _as_dict(value: Any) -> dict[str, Any]:
    return value if isinstance(value, dict) else {}


def _nested(value: dict[str, Any], *keys: str) -> Any:
    current: Any = value
    for key in keys:
        if not isinstance(current, dict):
            return None
        current = current.get(key)
    return current


def _int_value(*values: Any) -> int | None:
    for value in values:
        if value is None or value == "":
            continue
        try:
            return int(value)
        except (TypeError, ValueError):
            continue
    return None


def _float_value(*values: Any) -> float | None:
    for value in values:
        if value is None or value == "":
            continue
        try:
            return float(value)
        except (TypeError, ValueError):
            continue
    return None


def _excerpt(value: str | None) -> str | None:
    if not value:
        return None
    return value[-_EXCERPT_CHARS:]


def _json_dumps(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, default=str)


def _timeout_completed_process(command: list[str], exc: subprocess.TimeoutExpired) -> subprocess.CompletedProcess[str]:
    stdout = exc.stdout.decode("utf-8", errors="replace") if isinstance(exc.stdout, bytes) else (exc.stdout or "")
    stderr = exc.stderr.decode("utf-8", errors="replace") if isinstance(exc.stderr, bytes) else (exc.stderr or "")
    return subprocess.CompletedProcess(command, returncode=124, stdout=stdout, stderr=stderr)
