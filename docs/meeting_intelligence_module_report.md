# Meeting Intelligence Module — Technical Report

## Overview

The Meeting Intelligence module is an 8-stage, fully automated pipeline that converts raw audio/video recordings into structured intelligence: a speaker-attributed transcript, vector and keyword search indexes, an AI-generated summary, and extracted action items. It runs as an async Celery task and is designed to operate entirely on-premise with no external API calls at runtime.

---

## High-Level Architecture

```
Upload (API) → MinIO (storage) → Celery Task (meeting_pipeline.py)
                                        │
                ┌───────────────────────┼───────────────────────┐
                ▼                       ▼                       ▼
          Stage 1-4                Stage 5-7               Stage 8
    (Audio → Transcript)       (Chunk → Index)          (LLM Analysis)
                                        │                       │
                               ┌────────┴────────┐      ┌──────┴──────┐
                               ▼                 ▼      ▼             ▼
                            Milvus         Elasticsearch  Summary  Action Items
                      (vector search)    (keyword search) (Postgres)  (Postgres)
```

---

## Entry Point: API Upload (`src/api/routes/meetings.py`)

A client uploads a recording via `POST /api/meetings/upload` with a multipart form body containing:
- `file` — the recording (MP4, MKV, MOV, MP3, WAV, M4A, WEBM; max 500 MB)
- `title`, `platform`, `language` — metadata fields

The upload handler performs two security checks before accepting the file:
1. **Extension whitelist** — rejects any extension not in the allowed set.
2. **Magic-byte validation** — reads the file's binary header and compares it against known container signatures (e.g., `ftyp` for MP4, `EBML` for MKV/WebM, `ID3`/`RIFF` for MP3/WAV). A mismatched extension is rejected with HTTP 400, preventing content-type spoofing.

After validation the file is streamed to MinIO under the key `meetings/<uuid><ext>`, a `Meeting` row is created in PostgreSQL with `status="pending"`, and the Celery task `meeting.process` is dispatched to the `meeting` queue. The API returns HTTP 202 with the `meeting_id` and `task_id` for polling.

### Access Control

All read endpoints (`GET /api/meetings/`, `/{id}`, `/transcript`, `/summary`, `/action-items`) enforce participant-level RBAC:
- Regular users see only meetings where they appear in the `meeting_participants` table.
- Users with the `executive` role see all meetings.

---

## Celery Task: `process_meeting_task` (`src/workers/meeting_pipeline.py`)

The task is bound (`bind=True`) with `max_retries=2` and a 60-second retry countdown on failure. It is gated by the `MEETING_INTELLIGENCE_ENABLED` environment variable — the task raises immediately if the worker was not started with meeting intelligence support, preventing accidental heavy model loading on dev machines.

The task sets the meeting status to `"processing"` at the start and `"completed"` or `"failed"` at the end. Both the downloaded source file and the extracted WAV are cleaned up in a `finally` block regardless of pipeline outcome.

---

## Pipeline Stages

### Stage 1 — Audio Extraction (`src/multimodal/audio/extractor.py`)

**Input:** MinIO bucket + object key  
**Output:** Temporary 16 kHz mono WAV file on disk

`download_and_extract()` orchestrates two steps:
1. **Download** — validates the MinIO key against directory-traversal and character-injection attacks before calling `minio.fget_object()`.
2. **Extract** — calls FFmpeg with flags `-vn -acodec pcm_s16le -ar 16000 -ac 1` to strip video and produce a standard WAV format required by both Whisper and pyannote. Raises `RuntimeError` on non-zero FFmpeg exit.

Both the source file and the WAV are temporary files; their paths are returned to the pipeline which cleans them up unconditionally in `finally`.

---

### Stage 2 — Transcription (`src/services/meeting_intelligence/transcriber.py`)

**Input:** WAV path  
**Output:** `List[WhisperSegment]`

Uses `faster-whisper` (CTranslate2-optimised Whisper), loaded once and cached in a module-level singleton. Key settings:

| Parameter | Default | Notes |
|-----------|---------|-------|
| `WHISPER_MODEL` | `whisper-large-v3` | Any faster-whisper compatible model |
| `WHISPER_DEVICE` | `cuda` | `cpu` is also valid |
| `WHISPER_COMPUTE` | `float16` | GPU compute type |
| `WHISPER_BEAM_SIZE` | 5 | Beam search width |

Transcription runs with:
- **VAD filter** — pre-filters silent regions (`min_silence_duration_ms=500`) to reduce hallucinations.
- **Word timestamps** — enabled for precise temporal alignment with diarization.
- **Hallucination filter** — segments where `no_speech_prob > 0.8` are silently dropped.

Each retained segment becomes a `WhisperSegment` dataclass with `start`, `end`, `text`, `avg_logprob`, and `no_speech_prob`.

---

### Stage 3 — Speaker Diarization (`src/services/meeting_intelligence/diarizer.py`)

**Input:** WAV path  
**Output:** `List[DiarizationTurn]`

Uses `pyannote.audio` (version ≥3.x) to identify who is speaking and when. The pipeline is loaded once and cached. Two compatibility patches are applied at load time:

1. **`torch.load` patch** — forces `weights_only=False` during pipeline loading because pyannote checkpoints contain custom Python classes that are blocked by PyTorch 2.6's new default.
2. **`Model.from_pretrained` patch** — converts absolute path strings to `Path` objects so locally-hosted sub-models (segmentation, embedding) are loaded from disk rather than attempted as HuggingFace repo IDs.

Local model support is detected by looking for `<PYANNOTE_MODEL>/config.yaml`; if it exists the path object is passed directly, otherwise the repo ID string is used (with an optional HF token for gated models).

The raw pyannote output (which may be a `DiarizeOutput` dataclass in ≥3.x or an `Annotation` directly in older versions) is normalised with `getattr(output, "speaker_diarization", output)` before iterating tracks.

Each turn becomes a `DiarizationTurn(start, end, speaker)` where speaker is a label like `SPEAKER_00`.

---

### Stage 4 — Merge (`src/services/meeting_intelligence/merger.py`)

**Input:** `List[WhisperSegment]`, `List[DiarizationTurn]`  
**Output:** `List[MergedSegment]`

Assigns a speaker label to every Whisper segment using a **maximum temporal overlap** strategy: for each transcription segment, every diarization turn is examined and the speaker with the greatest overlap duration wins. Segments with no overlapping turn receive the label `"UNKNOWN"`.

Confidence is derived from Whisper's `avg_logprob` (range −∞ to 0) by the formula:

```
confidence = clip(1.0 + avg_logprob, 0.0, 1.0)
```

Timestamps are converted from seconds (float) to milliseconds (int) for database storage.

After the merge, the pipeline:
- Concatenates all segment texts into `full_text` for downstream LLM use.
- Persists a `Transcript` row with word count and average confidence.
- Defers segment persistence to after Stage 6 so that `chunk_id` back-references can be included.

---

### Stage 5 — Chunking (`src/services/meeting_intelligence/chunker.py`)

**Input:** `List[MergedSegment]`  
**Output:** `List[TranscriptChunk]`

Implements a **sliding-window chunker** with configurable token budget:

| Parameter | Env var | Default |
|-----------|---------|---------|
| Window size | `CHUNK_MAX_TOKENS` | 400 tokens |
| Overlap | `CHUNK_OVERLAP_TOKENS` | 50 tokens |

Token count is approximated as `word_count × 1.33` (no tokenizer required). When a window fills, it is emitted as a chunk. The window then rolls back by retaining tail segments totalling ≈50 tokens of overlap, ensuring adjacent chunks share context.

Each chunk's text is assembled as:

```
[SPEAKER_00]: text text text [SPEAKER_01]: text text ...
```

This embeds speaker identity directly into the chunk text, making it visible to both the embedding model and keyword search. The `speaker_label` field on each chunk records the **dominant** speaker (the one with the most segments in the window).

Each `TranscriptChunk` carries a UUID `chunk_id`, `meeting_id`, temporal bounds, and the formatted text.

---

### Stage 6 — Vector Indexing / Milvus (`src/data/vector_store/meeting_milvus_adapter.py`)

**Input:** `List[TranscriptChunk]`  
**Output:** Vectors inserted into Milvus collection `meeting_transcript_chunks`

Embedding is done by `BAAI/bge-large-en-v1.5` (1024 dimensions) via `sentence-transformers`, with L2 normalisation enabled (`normalize_embeddings=True`) to make dot-product equivalent to cosine similarity.

Chunk texts are embedded in batches (default 64) then bulk-inserted into Milvus. The collection schema and HNSW index are created automatically on first use:

| Field | Type | Notes |
|-------|------|-------|
| `id` | INT64 | Auto-increment primary key |
| `chunk_id` | VARCHAR(255) | UUID linking back to PostgreSQL |
| `meeting_id` | VARCHAR(255) | Parent meeting UUID |
| `speaker_label` | VARCHAR(100) | Dominant speaker |
| `start_time_ms` | INT64 | Chunk start time |
| `end_time_ms` | INT64 | Chunk end time |
| `text` | VARCHAR(65535) | Full chunk text (stored for retrieval) |
| `embedding` | FLOAT_VECTOR(1024) | HNSW index, COSINE metric |

**HNSW parameters:** M=16, efConstruction=200.

After insertion, `chunk_id` values are back-filled onto the segment dicts (by matching temporal bounds) before the segments are persisted to PostgreSQL. Milvus failures are caught and logged as warnings — the pipeline continues without vector search capability rather than aborting.

---

### Stage 7 — Keyword Indexing / Elasticsearch (`src/data/search/meeting_elasticsearch_adapter.py`)

**Input:** `List[TranscriptChunk]`  
**Output:** Documents indexed in Elasticsearch index `meeting_chunks`

Chunks are bulk-indexed using the Elasticsearch `helpers.bulk` API. The index is created automatically on first use with the English analyser applied to the `text` field for BM25 scoring. A lightweight language detector (`_detect_language`) labels each document `"ar"` if more than 30% of characters fall in the Arabic Unicode block, otherwise `"en"`.

Index mapping:

| Field | ES Type | Notes |
|-------|---------|-------|
| `chunk_id` | keyword | Document `_id`; deduplicates re-indexing |
| `meeting_id` | keyword | Filter by meeting |
| `speaker_label` | keyword | Filter by speaker |
| `start_time_ms` / `end_time_ms` | integer | Time-range filters |
| `text` | text | BM25 with English analyser |
| `lang` | keyword | `en` or `ar` |

Elasticsearch failures are also caught and logged as warnings — the pipeline continues.

---

### Stage 8 — LLM Analysis (`src/services/meeting_intelligence/analyser.py`)

**Input:** `full_text` (concatenated transcript)  
**Output:** Summary dict + list of action item dicts, both persisted to PostgreSQL

Two independent LLM calls are made to the on-premise Ollama service (default model: `qwen2.5:3b`, temperature 0.1):

#### 8a — Summary Generation

The transcript is truncated to 12,000 characters if needed. A structured system prompt instructs the model to return a JSON object with four keys:

```json
{
  "brief_summary": "3-5 sentence overview",
  "key_topics": ["topic1", "topic2"],
  "decisions_made": ["decision1"],
  "open_questions": ["question1"]
}
```

Markdown fences are stripped from the response before JSON parsing. On success a `MeetingSummary` row is written to PostgreSQL.

#### 8b — Action Item Extraction

A separate call extracts action items as a JSON array:

```json
[
  {
    "title": "string",
    "description": "string or null",
    "assigned_to": "person name or null",
    "due_date": "YYYY-MM-DD or null",
    "priority": "low|medium|high|critical",
    "source_quote": "verbatim quote from transcript"
  }
]
```

Failures in parsing return an empty list rather than raising. Extracted items are bulk-inserted as `ActionItem` rows with `created_by_ai=True`.

The analyser temporarily overrides the `LLM_MODEL` environment variable around the Ollama call so the meeting-specific model is used without affecting the global document RAG model.

---

## Data Storage Summary

| Store | Name | Purpose |
|-------|------|---------|
| PostgreSQL | `meetings` | Meeting metadata and lifecycle status |
| PostgreSQL | `transcripts` | Full text, word count, confidence |
| PostgreSQL | `transcript_segments` | Per-segment speaker labels, timestamps, text |
| PostgreSQL | `meeting_summaries` | LLM-generated summary + structured fields |
| PostgreSQL | `action_items` | AI-extracted action items with assignee, due date, priority |
| Milvus | `meeting_transcript_chunks` | 1024-dim embeddings for semantic search |
| Elasticsearch | `meeting_chunks` | BM25 keyword search index |
| MinIO | `enterprise-ai-meetings` | Raw recording files |

---

## Meeting Status Lifecycle

```
pending → processing → completed
                    ↘ failed
```

`actual_start` is stamped when status transitions to `"processing"`. `actual_end` and `duration_seconds` are computed when the status becomes `"completed"` or `"failed"`. On failure the task retries up to 2 times with a 60-second delay.

---

## Configuration Reference

| Environment Variable | Default | Description |
|----------------------|---------|-------------|
| `MEETING_INTELLIGENCE_ENABLED` | `false` | Gate — must be `true` on meeting worker |
| `MINIO_BUCKET_MEETINGS` | `enterprise-ai-meetings` | MinIO bucket for recordings |
| `MINIO_ENDPOINT` | `localhost:9000` | MinIO connection |
| `WHISPER_MODEL` | `whisper-large-v3` | faster-whisper model name |
| `WHISPER_DEVICE` | `cuda` | `cuda` or `cpu` |
| `WHISPER_COMPUTE` | `float16` | CTranslate2 compute type |
| `WHISPER_BEAM_SIZE` | `5` | Beam search width |
| `WHISPER_LANGUAGE` | `en` | Default transcription language |
| `PYANNOTE_MODEL` | `pyannote/speaker-diarization-3.1` | HF repo ID or local directory path |
| `PYANNOTE_HF_TOKEN` / `HF_TOKEN` | — | HuggingFace token for gated models |
| `PYANNOTE_DEVICE` | `cuda` | torch device for diarization |
| `MEETING_EMBEDDING_MODEL` | `BAAI/bge-large-en-v1.5` | Sentence-transformer model (1024-dim) |
| `MEETING_EMBED_BATCH` | `64` | Embedding batch size |
| `CHUNK_MAX_TOKENS` | `400` | Approximate tokens per chunk |
| `CHUNK_OVERLAP_TOKENS` | `50` | Overlap tokens between consecutive chunks |
| `MEETING_LLM_MODEL` | `qwen2.5:3b` | Ollama model for summary/action items |
| `MEETING_LLM_TEMPERATURE` | `0.1` | LLM temperature for structured output |
| `MEETING_MAX_UPLOAD_BYTES` | 500 MB | Maximum upload size |
| `MILVUS_HOST` / `MILVUS_PORT` | `localhost` / `19530` | Milvus connection |
| `ELASTICSEARCH_URL` | `http://localhost:9200` | ES connection |

---

## Key Design Decisions

- **Stage isolation** — each stage is a separate module with its own singleton model cache. Models are loaded lazily on first use and reused across task invocations within the same worker process.
- **Graceful degradation** — Stages 6 and 7 (Milvus, Elasticsearch) are wrapped in `try/except`; failure in either indexing store does not abort the pipeline. The core transcript and LLM analysis are always attempted.
- **Retry semantics** — the Celery task retries the entire pipeline (not individual stages) on exception. This is acceptable because all database writes are idempotent from a fresh state; in practice, failures are expected to be transient infrastructure issues.
- **No runtime internet access** — all models (Whisper, pyannote, BGE embeddings, Ollama LLM) run locally. pyannote sub-model loading via absolute path is explicitly supported by the `from_pretrained` patch.
- **Security at the boundary** — extension whitelisting, magic-byte validation, and MinIO key sanitization all occur at API ingress before any data reaches the pipeline.
- **Separation from document pipeline** — meeting data uses a distinct Milvus collection (`meeting_transcript_chunks`, 1024-dim) and ES index (`meeting_chunks`), keeping it isolated from the document RAG pipeline (`document_chunks`, 384-dim).
