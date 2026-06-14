"""Celery task — Meeting Intelligence Pipeline (Stages 1–8).

Orchestrates the full meeting processing flow:
  Stage 1  Audio extraction (FFmpeg)
  Stage 2  Transcription (faster-whisper)
  Stage 3  Speaker diarization (pyannote)
  Stage 4  Merge transcript + speaker labels
  Stage 5  Sliding-window chunking
  Stage 6  Embeddings → Milvus (meeting_transcript_chunks, dim=1024)
  Stage 7  Elasticsearch indexing (meeting_chunks)
  Stage 8  LLM summary + action item extraction

Environment variables
---------------------
MINIO_BUCKET_MEETINGS   MinIO bucket for meeting recordings (default: enterprise-ai-meetings)
MEETING_EMBEDDING_MODEL Sentence-transformer model for 1024-dim embeddings
                        (default: BAAI/bge-large-en-v1.5)
MEETING_EMBED_BATCH     Embedding batch size (default: 64)
"""

import logging
import os
import uuid
from pathlib import Path

from src.services.tasks import celery_app

logger = logging.getLogger(__name__)

MEETING_ENABLED = os.getenv("MEETING_INTELLIGENCE_ENABLED", "false").lower() == "true"

MINIO_BUCKET_MEETINGS  = os.getenv("MINIO_BUCKET_MEETINGS",  "enterprise-ai-meetings")
MEETING_EMBEDDING_MODEL = os.getenv("MEETING_EMBEDDING_MODEL", "BAAI/bge-large-en-v1.5")
MEETING_EMBED_BATCH    = int(os.getenv("MEETING_EMBED_BATCH", "64"))

_embed_model = None


def _get_embed_model():
    global _embed_model
    if _embed_model is None:
        from sentence_transformers import SentenceTransformer  # type: ignore
        logger.info("Loading meeting embedding model '%s'...", MEETING_EMBEDDING_MODEL)
        _embed_model = SentenceTransformer(MEETING_EMBEDDING_MODEL)
        logger.info("Meeting embedding model loaded.")
    return _embed_model


def _embed_chunks(texts: list[str]) -> list[list[float]]:
    """Embed texts using the 1024-dim BAAI model with L2 normalisation."""
    import numpy as np  # type: ignore
    model = _get_embed_model()
    embeddings = model.encode(
        texts,
        batch_size=MEETING_EMBED_BATCH,
        show_progress_bar=False,
        normalize_embeddings=True,  # L2 normalisation for cosine similarity
    )
    return embeddings.tolist()


@celery_app.task(name="meeting.process", bind=True, max_retries=2)
def process_meeting_task(self, meeting_id: str, minio_key: str) -> dict:
    """Process a meeting recording end-to-end.

    Args:
        meeting_id: UUID string of the meetings row (already created by API).
        minio_key:  MinIO object key for the recording.

    Returns:
        Dict with processing summary.
    """
    if not MEETING_ENABLED:
        raise ValueError(
            "Meeting Intelligence is disabled on this worker. "
            "In dev, use: make dev-up-meeting  "
            "In production, use the worker-meeting service."
        )

    from src.data.relational.database import SessionLocal
    from src.data.repositories import meeting_repository as repo

    db = SessionLocal()
    source_path = None
    wav_path = None

    try:
        mtg_uuid = uuid.UUID(meeting_id)
        meeting = repo.get_meeting(db, mtg_uuid)
        if not meeting:
            raise ValueError(f"Meeting {meeting_id} not found in database")

        repo.set_meeting_status(db, meeting, "processing")

        # -----------------------------------------------------------------
        # Stage 1 — Audio extraction
        # -----------------------------------------------------------------
        from src.multimodal.audio.extractor import download_and_extract
        source_path, wav_path = download_and_extract(MINIO_BUCKET_MEETINGS, minio_key)
        logger.info("[%s] Stage 1 done: %s", meeting_id, wav_path)

        # -----------------------------------------------------------------
        # Stage 2 — Transcription
        # -----------------------------------------------------------------
        from src.services.meeting_intelligence.transcriber import transcribe
        whisper_segs = transcribe(wav_path, language=meeting.language)
        logger.info("[%s] Stage 2 done: %d segments", meeting_id, len(whisper_segs))

        # -----------------------------------------------------------------
        # Stage 3 — Diarization
        # -----------------------------------------------------------------
        from src.services.meeting_intelligence.diarizer import diarize
        diarization_turns = diarize(wav_path)
        logger.info("[%s] Stage 3 done: %d turns", meeting_id, len(diarization_turns))

        # -----------------------------------------------------------------
        # Stage 4 — Merge
        # -----------------------------------------------------------------
        from src.services.meeting_intelligence.merger import merge
        merged_segs = merge(whisper_segs, diarization_turns)
        logger.info("[%s] Stage 4 done: %d merged segments", meeting_id, len(merged_segs))

        # Persist transcript + segments
        full_text = " ".join(s.text for s in merged_segs)
        word_count = len(full_text.split())
        confidence_avg = (
            sum(s.confidence for s in merged_segs) / len(merged_segs)
            if merged_segs else None
        )
        transcript = repo.create_transcript(
            db,
            meeting_id=mtg_uuid,
            full_text=full_text,
            word_count=word_count,
            transcription_model=os.getenv("WHISPER_MODEL", "whisper-large-v3"),
            language=meeting.language,
            confidence_avg=confidence_avg,
        )

        seg_dicts = [
            {
                "speaker_label": s.speaker_label,
                "start_time_ms": s.start_time_ms,
                "end_time_ms":   s.end_time_ms,
                "text":          s.text,
                "confidence":    s.confidence,
            }
            for s in merged_segs
        ]

        # -----------------------------------------------------------------
        # Stage 5 — Chunking
        # -----------------------------------------------------------------
        from src.services.meeting_intelligence.chunker import chunk_segments
        chunks = chunk_segments(merged_segs, meeting_id=meeting_id)
        logger.info("[%s] Stage 5 done: %d chunks", meeting_id, len(chunks))

        # -----------------------------------------------------------------
        # Stage 6 — Embeddings → Milvus
        # -----------------------------------------------------------------
        milvus_count = 0
        if chunks:
            try:
                from src.data.vector_store.meeting_milvus_adapter import (
                    connect as milvus_connect,
                    insert_embeddings,
                )
                texts = [c.text for c in chunks]
                embeddings = _embed_chunks(texts)

                milvus_connect()
                chunks_data = [
                    {
                        "chunk_id":      c.chunk_id,
                        "meeting_id":    c.meeting_id,
                        "speaker_label": c.speaker_label,
                        "start_time_ms": c.start_time_ms,
                        "end_time_ms":   c.end_time_ms,
                        "text":          c.text,
                        "embedding":     emb,
                    }
                    for c, emb in zip(chunks, embeddings)
                ]
                insert_embeddings(chunks_data=chunks_data)
                milvus_count = len(chunks_data)
                logger.info("[%s] Stage 6 done: %d vectors indexed", meeting_id, milvus_count)

                # Back-fill chunk_ids onto segment dicts
                chunk_map = {c.chunk_id: c for c in chunks}
                for seg_dict in seg_dicts:
                    for c in chunks:
                        if (
                            seg_dict["start_time_ms"] >= c.start_time_ms
                            and seg_dict["end_time_ms"] <= c.end_time_ms
                        ):
                            seg_dict["chunk_id"] = c.chunk_id
                            break
            except Exception as exc:
                logger.warning("[%s] Stage 6 failed (Milvus): %s", meeting_id, exc)

        # Persist segments (with chunk_ids if available)
        repo.bulk_create_segments(
            db,
            transcript_id=transcript.transcript_id,
            meeting_id=mtg_uuid,
            segments=seg_dicts,
        )

        # -----------------------------------------------------------------
        # Stage 7 — Elasticsearch indexing
        # -----------------------------------------------------------------
        es_count = 0
        if chunks:
            try:
                from src.data.search.meeting_elasticsearch_adapter import index_chunks
                es_chunks = [
                    {
                        "chunk_id":      c.chunk_id,
                        "meeting_id":    c.meeting_id,
                        "speaker_label": c.speaker_label,
                        "start_time_ms": c.start_time_ms,
                        "end_time_ms":   c.end_time_ms,
                        "text":          c.text,
                    }
                    for c in chunks
                ]
                index_chunks(es_chunks)
                es_count = len(es_chunks)
                logger.info("[%s] Stage 7 done: %d ES docs indexed", meeting_id, es_count)
            except Exception as exc:
                logger.warning("[%s] Stage 7 failed (Elasticsearch): %s", meeting_id, exc)

        # -----------------------------------------------------------------
        # Stage 8 — LLM: summary + action items
        # -----------------------------------------------------------------
        from src.services.meeting_intelligence.analyser import (
            extract_action_items,
            generate_summary,
        )

        summary_data = generate_summary(full_text)
        if summary_data:
            repo.create_summary(
                db,
                meeting_id=mtg_uuid,
                summary_type="brief",
                content=summary_data["brief_summary"],
                key_topics=summary_data["key_topics"],
                decisions_made=summary_data["decisions_made"],
                open_questions=summary_data["open_questions"],
                model_name=os.getenv("MEETING_LLM_MODEL", "qwen2.5:3b"),
            )
            logger.info("[%s] Stage 8a done: summary generated", meeting_id)

        action_items = extract_action_items(full_text)
        if action_items:
            repo.bulk_create_action_items(db, meeting_id=mtg_uuid, items=action_items)
            logger.info("[%s] Stage 8b done: %d action items extracted", meeting_id, len(action_items))

        repo.set_meeting_status(db, meeting, "completed")

        return {
            "meeting_id":     meeting_id,
            "status":         "completed",
            "segments":       len(merged_segs),
            "chunks":         len(chunks),
            "milvus_vectors": milvus_count,
            "es_docs":        es_count,
            "action_items":   len(action_items) if action_items else 0,
        }

    except Exception as exc:
        logger.error("[%s] Pipeline failed: %s", meeting_id, exc, exc_info=True)
        try:
            meeting = repo.get_meeting(db, uuid.UUID(meeting_id))
            if meeting:
                repo.set_meeting_status(db, meeting, "failed")
        except Exception:
            pass
        raise self.retry(exc=exc, countdown=60)

    finally:
        db.close()
        # Clean up temp files
        for p in (wav_path, source_path):
            if p and Path(p).exists():
                try:
                    Path(p).unlink()
                except Exception:
                    pass
