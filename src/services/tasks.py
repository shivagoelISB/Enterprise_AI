"""
Celery application entry point.

Referenced by docker-compose.yaml worker service:
    celery -A src.services.tasks worker --loglevel=info

Task modules are registered here as they are implemented.
"""

import os

from celery import Celery
from kombu import Queue

REDIS_URL = os.getenv("REDIS_URL", "redis://redis:6379/0")

celery_app = Celery(
    "enterprise_ai",
    broker=REDIS_URL,
    backend=REDIS_URL,
    include=[
        "src.services.pipeline.tasks",
        "src.workers.meeting_pipeline",
        "src.workers.document_enrichment",
    ],
)

celery_app.conf.update(
    task_serializer="json",
    result_serializer="json",
    accept_content=["json"],
    timezone="UTC",
    enable_utc=True,
    # Two queues: default for pipeline/search, low-throughput for background LLM enrichment
    task_queues=(
        Queue("celery"),       # default — pipeline, evals, meetings
        Queue("enrichment"),   # background LLM enrichment (rate-limited to 1/min)
    ),
    task_default_queue="celery",
    task_routes={
        "pipeline.enrich_document": {"queue": "enrichment"},
    },
    beat_schedule={
        "nightly-promptfoo-evals": {
            "task": "pipeline.run_evals",
            "schedule": float(os.getenv("EVAL_SCHEDULE_SECONDS", str(24 * 60 * 60))),  # default: every 24h
        },
    },
)

# Alias expected by the -A flag
app = celery_app
