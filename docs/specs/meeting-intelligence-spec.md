# Meeting Intelligence Specification

## Purpose
- Process meeting recordings into transcripts, diarized speaker segments, searchable transcript chunks, summaries, and action items.
- Provide APIs for meeting upload, meeting access, transcript retrieval, summary retrieval, action-item retrieval, and synthetic evaluation fixture browsing.

## Users
| User / role | Implemented behavior |
|---|---|
| `executive` | Can list/access all operational meetings and all evaluation samples. |
| Meeting participant | Can list/access meetings where `meeting_participants.user_id` matches the authenticated user. |
| Synthetic speaker user | Can view evaluation samples only when username maps to configured speaker aliases in `SAMPLE_MEETING_SPEAKER_ALIASES`. |
| Other authenticated user | Cannot list/access meetings unless participant or executive. |

## Current capabilities
- Upload audio/video recording:
  - `POST /api/meetings/upload`
- List accessible operational meetings:
  - `GET /api/meetings/`
- Retrieve operational meeting detail:
  - `GET /api/meetings/{meeting_id}`
- Retrieve transcript and segments:
  - `GET /api/meetings/{meeting_id}/transcript`
- Retrieve generated summaries:
  - `GET /api/meetings/{meeting_id}/summary`
- Retrieve action items:
  - `GET /api/meetings/{meeting_id}/action-items`
- Browse synthetic evaluation samples:
  - `GET /api/meetings/evaluation-samples`
- End-to-end Celery pipeline stages in `src/workers/meeting_pipeline.py`:
  - FFmpeg audio extraction
  - faster-whisper transcription
  - pyannote diarization
  - transcript/speaker merge
  - sliding-window chunking
  - Milvus indexing
  - Elasticsearch indexing
  - LLM summary and action-item extraction

## Inputs
| Input | Source | Constraints |
|---|---|---|
| Recording file | `/api/meetings/upload` multipart `file` | Allowed suffixes: `.mp4`, `.mkv`, `.mov`, `.mp3`, `.wav`, `.m4a`, `.webm`. |
| Title | `/api/meetings/upload` form `title` | Required, 1-256 chars. |
| Platform | `/api/meetings/upload` form `platform` | Optional, default `other`, max 64 chars. |
| Language | `/api/meetings/upload` form `language` | Optional, default `en`, max 8 chars. |
| Max upload size | `MEETING_MAX_UPLOAD_BYTES` | Default 500 MB. |
| Evaluation fixture query | `/api/meetings/evaluation-samples?limit=` | Default max controlled by endpoint validation. |

Upload validates both extension and magic bytes before storing the object.

## Outputs
| Output | Destination |
|---|---|
| Raw recording | MinIO bucket `MINIO_BUCKET_MEETINGS`, default `enterprise-ai-meetings`. |
| Meeting status | PostgreSQL `meetings.status`: `pending`, `processing`, `completed`, `failed`. |
| Transcript | PostgreSQL `transcripts`. |
| Segments | PostgreSQL `transcript_segments`. |
| Transcript chunk vectors | Milvus `meeting_transcript_chunks`. |
| Transcript BM25 docs | Elasticsearch `meeting_chunks`. |
| Summary | PostgreSQL `meeting_summaries`, currently `summary_type='brief'`. |
| Action items | PostgreSQL `action_items`. |
| Evaluation samples | PostgreSQL `sample_meetings_for_evaluation`. |

## Core workflows
- **Upload and queue**
  - `POST /api/meetings/upload` reads the file into memory up to the configured limit.
  - API validates suffix and magic bytes.
  - API uploads to MinIO under `meetings/{uuid}{suffix}`.
  - API creates a `meetings` row through `meeting_repository.create_meeting()`.
  - API queues Celery task `meeting.process` on queue `meeting`.
- **Processing pipeline**
  - `worker-meeting` runs with `MEETING_INTELLIGENCE_ENABLED=true`.
  - Stage 1: `src/multimodal/audio/extractor.py` downloads from MinIO and extracts 16 kHz mono WAV through FFmpeg.
  - Stage 2: `src/services/meeting_intelligence/transcriber.py` uses faster-whisper and filters high no-speech probability segments.
  - Stage 3: `src/services/meeting_intelligence/diarizer.py` uses pyannote.
  - Stage 4: `src/services/meeting_intelligence/merger.py` merges speaker turns with Whisper segments.
  - Stage 5: `src/services/meeting_intelligence/chunker.py` creates overlapping transcript chunks with speaker labels.
  - Stage 6: `src/data/vector_store/meeting_milvus_adapter.py` writes 1024-dim embeddings to Milvus.
  - Stage 7: `src/data/search/meeting_elasticsearch_adapter.py` indexes chunks to Elasticsearch.
  - Stage 8: `src/services/meeting_intelligence/analyser.py` uses Ollama to generate JSON summary/action item outputs.
  - Pipeline sets status to `completed` or retries and marks `failed`.
- **Operational retrieval**
  - Authenticated users list only accessible meetings.
  - Detail/transcript/summary/action routes call `_check_meeting_access()`.
- **Evaluation fixture browsing**
  - Frontend `frontend/src/pages/MeetingIntelligence.tsx` calls `fetchEvaluationMeetings()`.
  - Endpoint reads `sample_meetings_for_evaluation` and restricts non-executive users to configured speaker aliases.

## Data dependencies
| Table / collection | Purpose |
|---|---|
| `meetings` | Operational meeting registry and processing status. |
| `meeting_participants` | Access control for non-executive users. |
| `transcripts` | Full transcript text and transcription metadata. |
| `transcript_segments` | Timed diarized transcript segments and optional `chunk_id`. |
| `meeting_summaries` | LLM-generated summary, topics, decisions, open questions. |
| `action_items` | LLM-extracted action items. |
| `sample_meetings_for_evaluation` | Synthetic fixture browser source. |
| `meeting_eval_runs`, `meeting_eval_results` | Evaluation metrics storage. |
| `synthetic_speaker_profiles`, `synthetic_speaker_identity_eval` | Speaker identity evaluation storage. |
| Milvus `meeting_transcript_chunks` | Semantic transcript retrieval. |
| Elasticsearch `meeting_chunks` | Keyword transcript retrieval. |

## API dependencies
| Route | File | Purpose |
|---|---|---|
| `POST /api/meetings/upload` | `src/api/routes/meetings.py` | Upload and queue processing. |
| `GET /api/meetings/` | `src/api/routes/meetings.py` | List accessible operational meetings. |
| `GET /api/meetings/evaluation-samples` | `src/api/routes/meetings.py` | List synthetic evaluation fixtures. |
| `GET /api/meetings/{meeting_id}` | `src/api/routes/meetings.py` | Meeting detail. |
| `GET /api/meetings/{meeting_id}/transcript` | `src/api/routes/meetings.py` | Full transcript and segments. |
| `GET /api/meetings/{meeting_id}/summary` | `src/api/routes/meetings.py` | Generated summaries. |
| `GET /api/meetings/{meeting_id}/action-items` | `src/api/routes/meetings.py` | Extracted action items. |
| `POST /api/query/` | `src/api/routes/query.py` | Searches meeting chunks together with document chunks. |
| `POST /api/query/stream` | `src/api/routes/query.py` | Streams answers with meeting chunk citations when meetings are retrieved. |

## Storage dependencies
| Store | Use |
|---|---|
| MinIO | Raw uploaded recordings. |
| PostgreSQL | Meeting metadata, access, transcripts, summaries, action items, evaluation samples/results. |
| Redis | Celery broker/backend. |
| Milvus | Meeting transcript semantic index. |
| Elasticsearch | Meeting transcript BM25 index. |
| Ollama | Summary and action-item extraction. |
| Local model volume | Whisper, pyannote, and meeting embedding models mounted via `MODELS_DIR`. |

## Constraints
- Meeting worker must run with `MEETING_INTELLIGENCE_ENABLED=true`; the general `worker` service explicitly sets it to `false`.
- Default dedicated service is `worker-meeting` in `docker-compose.yaml` with `--concurrency=1 -Q meeting`.
- `MEETING_EMBEDDING_MODEL` defaults to `BAAI/bge-large-en-v1.5` and must produce 1024-dim vectors.
- Whisper defaults in code are CUDA/large model, but `.env.example` dev values use CPU/base model.
- Pyannote models may require pre-download and local path configuration; `.env.example` sets `HF_HUB_OFFLINE=1`.
- Stage 6/7 indexing failures are logged as warnings and do not necessarily stop transcript persistence.
- LLM summary/action extraction expects valid JSON; invalid JSON results are skipped.

## Known limitations
- Frontend Meeting Intelligence page currently shows synthetic evaluation fixtures, not the operational `/api/meetings/` list or upload workflow.
- Upload route does not require authentication and does not assign `organizer_id` or participants to the created meeting.
- Without participant rows, non-executive users cannot access newly uploaded operational meetings.
- Action item assignment stores `assigned_name`; matching to `assigned_to` user IDs is not implemented in the pipeline.
- Meeting analyzer truncates transcript text to 12,000 characters before LLM analysis.
- No route is implemented to update action item status, edit summaries, add participants, or delete meetings.

## Deployment notes
- Required services in Compose:
  - `api`, `worker-meeting`, `postgres`, `redis`, `minio`, `milvus`, `elasticsearch`, `ollama`
- Important env vars:
  - `MINIO_BUCKET_MEETINGS`, `MEETING_MAX_UPLOAD_BYTES`
  - `MEETING_INTELLIGENCE_ENABLED`
  - `MEETING_EMBEDDING_MODEL`, `MEETING_EMBED_BATCH`
  - `MEETING_LLM_MODEL`, `MEETING_LLM_TEMPERATURE`
  - `WHISPER_MODEL`, `WHISPER_DEVICE`, `WHISPER_COMPUTE`, `WHISPER_BEAM_SIZE`, `WHISPER_LANGUAGE`
  - `PYANNOTE_MODEL`, `PYANNOTE_DEVICE`, `PYANNOTE_HF_TOKEN`, `HF_HUB_OFFLINE`
  - `CHUNK_MAX_TOKENS`, `CHUNK_OVERLAP_TOKENS`
- PostgreSQL DDL files:
  - `infra/docker/postgres/05_meeting_intelligence_ddl.sql`
  - `infra/docker/postgres/11_sample_meetings_eval_ddl.sql`
  - `infra/docker/postgres/12_meeting_eval_ddl.sql`
  - `infra/docker/postgres/13_meeting_eval_summary_views.sql`
  - `infra/docker/postgres/15_synthetic_speaker_identity_eval_ddl.sql`
  - `infra/docker/postgres/19_speaker_users.sql`
