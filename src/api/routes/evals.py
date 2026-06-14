"""Eval management routes — trigger and inspect promptfoo and chunking evaluations."""

import logging
from typing import Optional
from uuid import UUID

from fastapi import APIRouter, BackgroundTasks, Query
from pydantic import BaseModel
from sqlalchemy import desc, distinct, select

from src.services.pipeline.tasks import list_available_eval_tests, run_evals_task

logger = logging.getLogger(__name__)
router = APIRouter(prefix="/api/evals", tags=["Evals"])


class EvalResponse(BaseModel):
    task_id: str
    status: str
    message: str


class EvalResultResponse(BaseModel):
    task_id: str
    status: str
    result: dict | None


class EvalRunRequest(BaseModel):
    test_indices: list[int] | None = None  # 1-based indices into rag_tests.yaml; None → run all


class EvalAvailableTest(BaseModel):
    idx: int
    description: str
    question: str | None = None
    judged: bool = False  # True when test has ground_truth + llm-rubric


class EvalAvailableTestsResponse(BaseModel):
    tests: list[EvalAvailableTest]


@router.get("/tests", response_model=EvalAvailableTestsResponse)
async def list_eval_tests() -> EvalAvailableTestsResponse:
    """Return the catalogue of RAG eval tests so the UI can let the user pick a subset."""
    return EvalAvailableTestsResponse(tests=list_available_eval_tests())


@router.post("/run", response_model=EvalResponse)
async def trigger_evals(req: EvalRunRequest | None = None) -> EvalResponse:
    """Trigger a promptfoo eval run. Body may include test_indices to run only a subset."""
    indices = req.test_indices if req else None
    task = run_evals_task.delay(test_indices=indices)
    logger.info("Eval task queued: %s (indices=%s)", task.id, indices)
    label = f"{len(indices)} tests" if indices else "all tests"
    return EvalResponse(
        task_id=task.id,
        status="queued",
        message=f"Promptfoo eval started ({label}). Task ID: {task.id}",
    )


@router.post("/cancel/{task_id}", response_model=EvalResponse)
async def cancel_eval(task_id: str) -> EvalResponse:
    """Revoke an in-flight eval task and SIGTERM its promptfoo subprocess."""
    from src.services.tasks import celery_app
    celery_app.control.revoke(task_id, terminate=True, signal="SIGTERM")
    logger.info("Eval task revoked: %s", task_id)
    return EvalResponse(task_id=task_id, status="revoked", message="Cancellation requested.")


@router.get("/status/{task_id}", response_model=EvalResultResponse)
async def eval_status(task_id: str) -> EvalResultResponse:
    """Get the status of an eval task. Returns progress meta during PROGRESS state."""
    from src.services.tasks import celery_app
    result = celery_app.AsyncResult(task_id)

    if result.state == "PROGRESS":
        info = result.info if isinstance(result.info, dict) else None
        payload = info
    elif result.ready():
        payload = result.result if isinstance(result.result, dict) else None
    else:
        payload = None

    return EvalResultResponse(
        task_id=task_id,
        status=result.state,
        result=payload,
    )


# ── Chunking evaluation endpoints ───────────────────────────────────


class ChunkingEvalRequest(BaseModel):
    strategies: list[str] | None = None
    log_db: bool = False


class ScorecardRow(BaseModel):
    strategy: str
    structural: float
    retrieval: float
    rag_usefulness: float
    governance: float
    operational: float
    weighted_score: float
    rank: int


class ChunkingEvalResponse(BaseModel):
    scorecards: list[ScorecardRow]


@router.post("/chunking/run", response_model=ChunkingEvalResponse)
async def run_chunking_eval(req: ChunkingEvalRequest) -> ChunkingEvalResponse:
    """Run the chunking evaluation framework on the built-in benchmark dataset."""
    from src.services.evaluation.benchmark import build_benchmark_dataset
    from src.services.evaluation.reporting import build_scorecard_table
    from src.services.evaluation.runner import EvaluationRunner

    runner = EvaluationRunner(strategies=req.strategies)
    benchmarks = build_benchmark_dataset()
    scorecards = runner.run(benchmarks)

    if req.log_db:
        _log_scorecards_to_db(scorecards)

    rows = build_scorecard_table(scorecards)
    return ChunkingEvalResponse(
        scorecards=[ScorecardRow(**r) for r in rows],
    )


def _log_scorecards_to_db(scorecards):
    """Best-effort log to PostgreSQL — failures are logged, not raised."""
    try:
        from src.services.evaluation.db import (
            create_eval_tables,
            get_eval_session,
            log_metrics,
            log_run,
            log_scorecard,
        )
        create_eval_tables()
        session = get_eval_session()
        for sc in scorecards:
            run_id = log_run(session, sc.strategy_name, {"weighted_score": sc.weighted_score})
            log_metrics(session, run_id, sc.metrics)
            log_scorecard(session, run_id, sc)
        session.commit()
        session.close()
    except Exception:
        logger.exception("Failed to log chunking eval results to DB")


# ── Classification evaluation endpoints ─────────────────────────────


@router.get("/classification/models")
def list_classification_models():
    """List classifier models that have stored evaluation results."""
    from src.services.evaluation.classification_db import (
        classification_eval_results,
        classification_eval_runs,
        get_session,
    )

    session = get_session()
    try:
        model_rows = session.execute(
            select(distinct(classification_eval_results.c.classifier_model_name))
            .where(classification_eval_results.c.classifier_model_name.is_not(None))
            .order_by(classification_eval_results.c.classifier_model_name)
        ).all()
        models = []
        for (model_name,) in model_rows:
            latest_run = session.execute(
                select(classification_eval_runs)
                .where(classification_eval_runs.c.model_name == model_name)
                .order_by(desc(classification_eval_runs.c.started_at))
                .limit(1)
            ).mappings().first()
            total_docs = session.execute(
                select(classification_eval_results.c.id)
                .where(classification_eval_results.c.classifier_model_name == model_name)
            ).all()
            models.append({
                "model_name": model_name,
                "latest_run_id": str(latest_run["run_id"]) if latest_run else None,
                "latest_status": latest_run["status"] if latest_run else None,
                "latest_run_name": latest_run["run_name"] if latest_run else None,
                "latest_started_at": latest_run["started_at"].isoformat() if latest_run and latest_run["started_at"] else None,
                "latest_completed_at": latest_run["completed_at"].isoformat() if latest_run and latest_run["completed_at"] else None,
                "total_results": len(total_docs),
            })
        return {"models": models}
    finally:
        session.close()


@router.get("/classification/runs")
def list_classification_runs(limit: int = Query(25, ge=1, le=100)):
    """List recent classification evaluation runs."""
    from src.services.evaluation.classification_db import classification_eval_runs, get_session

    session = get_session()
    try:
        rows = session.execute(
            select(classification_eval_runs)
            .order_by(desc(classification_eval_runs.c.started_at))
            .limit(limit)
        ).mappings()
        return {"runs": [_json_ready(dict(row)) for row in rows]}
    finally:
        session.close()


@router.get("/classification/runs/{run_id}/metrics")
def get_classification_run_metrics(run_id: str):
    """Return metrics for one classification evaluation run."""
    from src.services.evaluation.classification_metrics import summarize_run

    return summarize_run(run_id)


@router.get("/classification/runs/{run_id}/errors")
def get_classification_run_errors(run_id: str, limit: int = Query(50, ge=1, le=200)):
    """Return rows with classification errors or JSON parse issues."""
    from src.services.evaluation.classification_db import classification_eval_results, get_session

    session = get_session()
    try:
        uid = UUID(str(run_id))
        rows = session.execute(
            select(classification_eval_results)
            .where(
                classification_eval_results.c.run_id == uid,
                (classification_eval_results.c.error_message.is_not(None))
                | (classification_eval_results.c.is_valid_json.is_(False)),
            )
            .order_by(desc(classification_eval_results.c.created_at))
            .limit(limit)
        ).mappings()
        return {"errors": [_json_ready(dict(row)) for row in rows]}
    finally:
        session.close()


@router.get("/classification/model-metrics")
def get_classification_model_metrics(
    model_name: str = Query(...),
    run_id: str | None = Query(None),
):
    """Return latest-run metrics and deeper class insights for a classifier model."""
    from src.services.evaluation.classification_db import (
        classification_eval_results,
        classification_eval_runs,
        get_session,
    )
    from src.services.evaluation.classification_metrics import (
        compute_accuracy,
        compute_confusion_matrix,
        compute_precision_recall_f1,
    )

    session = get_session()
    try:
        run_row = _run_for_model(session, model_name, run_id)
        if run_row is None:
            return {"model_name": model_name, "run_id": None, "total_docs": 0}
        run_uuid = run_row["run_id"]

        rows = [
            dict(row)
            for row in session.execute(
                select(classification_eval_results).where(
                    classification_eval_results.c.run_id == run_uuid,
                    classification_eval_results.c.classifier_model_name == model_name,
                )
            ).mappings()
        ]
        doc_prf = compute_precision_recall_f1(rows, "doc_type_actual", "doc_type_pred")
        sens_prf = compute_precision_recall_f1(rows, "sensitivity_actual", "sensitivity_pred")
        latency = sorted(row["latency_ms"] for row in rows if row.get("latency_ms") is not None)
        total = len(rows)
        errors = sum(1 for row in rows if row.get("error_message"))
        invalid_json = sum(1 for row in rows if row.get("is_valid_json") is False)
        classification_accuracy = _mean([
            compute_accuracy(rows, "doc_type"),
            compute_accuracy(rows, "sensitivity"),
        ])

        return {
            "model_name": model_name,
            "run_id": str(run_uuid),
            "run_name": run_row["run_name"],
            "run_status": run_row["status"],
            "run_started_at": run_row["started_at"].isoformat() if run_row["started_at"] else None,
            "run_completed_at": run_row["completed_at"].isoformat() if run_row["completed_at"] else None,
            "dataset_name": run_row["dataset_name"],
            "total_docs": total,
            "accuracy": classification_accuracy,
            "precision": _mean([doc_prf["macro_avg"]["precision"], sens_prf["macro_avg"]["precision"]]),
            "recall": _mean([doc_prf["macro_avg"]["recall"], sens_prf["macro_avg"]["recall"]]),
            "f1": _mean([doc_prf["macro_avg"]["f1"], sens_prf["macro_avg"]["f1"]]),
            "latency_p50_ms": _percentile(latency, 0.50),
            "latency_p95_ms": _percentile(latency, 0.95),
            "invalid_json_rate": invalid_json / total if total else 0.0,
            "error_rate": errors / total if total else 0.0,
            "doc_type": {
                "accuracy": compute_accuracy(rows, "doc_type"),
                "per_class": doc_prf,
                "confusion_matrix": compute_confusion_matrix(rows, "doc_type_actual", "doc_type_pred"),
            },
            "sensitivity": {
                "accuracy": compute_accuracy(rows, "sensitivity"),
                "per_class": sens_prf,
                "confusion_matrix": compute_confusion_matrix(rows, "sensitivity_actual", "sensitivity_pred"),
            },
            "entity_recognition": {
                "precision": _avg_row_metric(rows, "entity_precision"),
                "recall": _avg_row_metric(rows, "entity_recall"),
                "f1": _avg_row_metric(rows, "entity_f1"),
            },
            "keyword_extraction": {
                "precision_at_k": _avg_row_metric(rows, "keyword_precision_at_k"),
                "recall_at_k": _avg_row_metric(rows, "keyword_recall_at_k"),
                "f1_at_k": _avg_row_metric(rows, "keyword_f1_at_k"),
                "jaccard": _avg_row_metric(rows, "keyword_jaccard"),
                "k": _first_row_metric(rows, "keyword_k"),
            },
            "summarization": {
                "overall_score": _avg_row_metric(rows, "summary_overall_score"),
                "coverage_score": _avg_row_metric(rows, "summary_coverage_score"),
                "no_hallucination_score": _avg_row_metric(rows, "summary_no_hallucination_score"),
                "sensitivity_compliance_score": _avg_row_metric(rows, "summary_sensitivity_compliance_score"),
                "clarity_conciseness_score": _avg_row_metric(rows, "summary_clarity_conciseness_score"),
                "obligations_score": _avg_row_metric(rows, "summary_obligations_score"),
            },
            "insights": _build_insights(doc_prf, sens_prf),
        }
    finally:
        session.close()


def _run_for_model(session, model_name: str, run_id: str | None):
    from src.services.evaluation.classification_db import classification_eval_runs

    if run_id:
        return session.execute(
            select(classification_eval_runs)
            .where(
                classification_eval_runs.c.run_id == UUID(str(run_id)),
                classification_eval_runs.c.model_name == model_name,
            )
            .limit(1)
        ).mappings().first()

    return session.execute(
        select(classification_eval_runs)
        .where(classification_eval_runs.c.model_name == model_name)
        .order_by(
            desc(classification_eval_runs.c.status == "completed"),
            desc(classification_eval_runs.c.started_at),
        )
        .limit(1)
    ).mappings().first()


def _build_insights(doc_prf: dict, sens_prf: dict) -> dict:
    return {
        "policy_identification": _class_insight("policy", doc_prf, "finding policies", "policy documents"),
        "contract_identification": _class_insight("contract", doc_prf, "finding contracts", "contract documents"),
        "confidential_classification": _class_insight(
            "confidential",
            sens_prf,
            "flagging confidential documents",
            "confidential documents",
        ),
        "restricted_classification": _class_insight(
            "restricted",
            sens_prf,
            "flagging restricted documents",
            "restricted documents",
        ),
    }


def _class_insight(label: str, metrics: dict, precision_phrase: str, recall_phrase: str) -> dict:
    row = metrics.get(label, {})
    precision = float(row.get("precision", 0.0))
    recall = float(row.get("recall", 0.0))
    if precision >= 0.99 and recall >= 0.99:
        text = f"Near-perfect {precision_phrase} and does not miss {recall_phrase}."
    elif recall >= 0.99:
        text = f"Does not miss {recall_phrase}, with {precision:.0%} precision."
    elif precision >= 0.99:
        text = f"100% precision in {precision_phrase}; review missed {recall_phrase}."
    elif recall < 0.70:
        text = f"May miss {recall_phrase}; recall is {recall:.0%}."
    elif precision < 0.70:
        text = f"Produces extra {label} predictions; precision is {precision:.0%}."
    else:
        text = f"Balanced performance for {label}: {precision:.0%} precision and {recall:.0%} recall."
    return {"precision": precision, "recall": recall, "f1": float(row.get("f1", 0.0)), "text": text}


def _percentile(values: list[int], quantile: float):
    if not values:
        return None
    index = (len(values) - 1) * quantile
    lower = int(index)
    upper = min(lower + 1, len(values) - 1)
    weight = index - lower
    return values[lower] * (1 - weight) + values[upper] * weight


def _mean(values: list[float]) -> float:
    return sum(values) / len(values) if values else 0.0


def _avg_row_metric(rows: list[dict], key: str) -> float | None:
    values = [float(row[key]) for row in rows if row.get(key) is not None]
    return sum(values) / len(values) if values else None


def _first_row_metric(rows: list[dict], key: str):
    for row in rows:
        if row.get(key) is not None:
            return row[key]
    return None


def _json_ready(row: dict):
    return {key: str(value) if hasattr(value, "hex") else value for key, value in row.items()}
