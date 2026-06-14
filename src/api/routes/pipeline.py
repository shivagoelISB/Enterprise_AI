"""Pipeline management routes."""

import logging
import os
from typing import Optional

from fastapi import APIRouter, BackgroundTasks, HTTPException
from pydantic import BaseModel, field_validator

from src.services.pipeline.tasks import process_documents_task

logger = logging.getLogger(__name__)
router = APIRouter(prefix="/api/pipeline", tags=["Pipeline"])

# Only these bucket names may be referenced via the API.
# Add new buckets here as the platform grows; never accept arbitrary strings.
_ALLOWED_BUCKETS: frozenset[str] = frozenset(
    b.strip()
    for b in os.getenv(
        "ALLOWED_PIPELINE_BUCKETS",
        "enterprise-ai-docs,enterprise-ai-meetings",
    ).split(",")
    if b.strip()
)


class PipelineRequest(BaseModel):
    bucket: str = "enterprise-ai-docs"
    clean: bool = False

    @field_validator("bucket")
    @classmethod
    def bucket_must_be_allowed(cls, v: str) -> str:
        if v not in _ALLOWED_BUCKETS:
            raise ValueError(
                f"Bucket '{v}' is not permitted. Allowed buckets: {sorted(_ALLOWED_BUCKETS)}"
            )
        return v


class PipelineResponse(BaseModel):
    task_id: str
    status: str
    message: str


class MinIOEvent(BaseModel):
    """MinIO webhook event payload (S3-compatible)."""
    EventName: Optional[str] = None
    Key: Optional[str] = None


@router.post("/run", response_model=PipelineResponse)
async def trigger_pipeline(request: PipelineRequest) -> PipelineResponse:
    """Trigger the document ingestion pipeline asynchronously via Celery."""
    task = process_documents_task.delay(bucket=request.bucket, clean=request.clean)
    logger.info("Pipeline task queued: %s (bucket=%s, clean=%s)", task.id, request.bucket, request.clean)
    return PipelineResponse(
        task_id=task.id,
        status="queued",
        message=f"Pipeline started for bucket '{request.bucket}'. Task ID: {task.id}",
    )


@router.get("/status/{task_id}")
async def pipeline_status(task_id: str):
    """Get the status of a pipeline task."""
    from src.services.tasks import celery_app
    result = celery_app.AsyncResult(task_id)
    return {
        "task_id": task_id,
        "status": result.status,
        "result": result.result if result.ready() else None,
    }


@router.post("/webhook/minio")
async def minio_webhook(event: MinIOEvent, background_tasks: BackgroundTasks):
    """Receive MinIO bucket notifications and trigger the pipeline.

    Configure in MinIO Console:
      Bucket → Events → Webhook → URL: http://api:8000/api/pipeline/webhook/minio
      Events: s3:ObjectCreated:*
    """
    event_name = event.EventName or ""
    if not event_name.startswith("s3:ObjectCreated"):
        return {"status": "ignored", "event": event_name}

    logger.info("MinIO webhook received: %s for key=%s", event_name, event.Key)
    task = process_documents_task.delay(bucket="enterprise-ai-docs", clean=False)
    return {"status": "queued", "task_id": task.id}
