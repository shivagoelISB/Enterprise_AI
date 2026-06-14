# AI E-Library Module — Technical Report

## Table of Contents

1. [Overview](#overview)
2. [High-Level Architecture](#high-level-architecture)
3. [Ingestion Pipeline](#ingestion-pipeline)
   - [Entry Point: run_pipeline.py](#entry-point-run_pipelinepy)
   - [Document Pipeline Orchestration](#document-pipeline-orchestration)
   - [File Extraction](#file-extraction)
   - [Content-Aware Chunking](#content-aware-chunking)
4. [Document Enrichment (E-Library Core)](#document-enrichment-e-library-core)
   - [PII Scanning](#pii-scanning)
   - [Content Hashing & Deduplication](#content-hashing--deduplication)
   - [Async Enrichment via Celery](#async-enrichment-via-celery)
   - [Analyser: Classification + Summarisation](#analyser-classification--summarisation)
   - [Keyword Extraction (KeyBERT)](#keyword-extraction-keybert)
   - [Named Entity Recognition (GLiNER)](#named-entity-recognition-gliner)
   - [Spreadsheet Profiler](#spreadsheet-profiler)
5. [Compliance & Retention Tagging](#compliance--retention-tagging)
6. [Storage Layer](#storage-layer)
7. [Observability](#observability)
8. [Configuration Reference](#configuration-reference)
9. [Data Flow Diagram](#data-flow-diagram)
10. [Key Design Decisions](#key-design-decisions)

---

## Overview

The AI E-Library module is a document ingestion and enrichment system that:

- Ingests PDF, XLSX, and TXT files from MinIO object storage
- Extracts and indexes text chunks into Milvus (vector search) and Elasticsearch (keyword search)
- Enriches each document asynchronously with LLM-driven classification, summarisation, and NLP-driven keyword/entity extraction
- Enforces PII detection, duplicate prevention, sensitivity classification, and compliance retention tagging

The module is designed to never block the search path — documents are searchable immediately after embedding, with LLM enrichment arriving seconds to minutes later via Celery.

---

## High-Level Architecture

```
MinIO Bucket (enterprise-ai-docs)
    │
    ▼
scripts/run_pipeline.py   ← CLI entry point / batch runner
    │
    ▼
document_pipeline.py::run_pipeline()
    │  (ThreadPoolExecutor, PIPELINE_WORKERS workers)
    ▼
document_pipeline.py::process_document()
    │
    ├─ 1. Extract chunks (PDF/Excel/TXT)
    │       └─ Smart chunking (ChunkingOrchestrator) or Legacy (word-window)
    │
    ├─ 2. Content hash → exact-duplicate check (Postgres)
    │
    ├─ 3. PII scan (per chunk, regex patterns)
    │
    ├─ 4. Embed chunks (sentence-transformers, batch=32)
    │
    ├─ 5. Register document in Postgres (placeholder enrichment)
    │
    ├─ 6. Push to Milvus + Elasticsearch
    │
    ├─ 7. Log audit event (document_events)
    │
    └─ 8. Dispatch async enrichment → Celery queue "enrichment"
              │
              ▼
         enrich_document_task (Celery worker)
              │
              ├─ analyse_document()
              │     ├─ Classification (Ollama LLM, first 6k chars)
              │     ├─ Keywords (KeyBERT — full doc)
              │     ├─ Entities (GLiNER NER — first 2k chars)
              │     └─ Summarisation (Stuff or Refine strategy)
              │
              ├─ Update Postgres document record
              └─ Compliance tag (retention policy assignment)
```

---

## Ingestion Pipeline

### Entry Point: [run_pipeline.py](scripts/run_pipeline.py)

The CLI script is the primary way to run batch ingestion outside of Celery. Key arguments:

| Argument | Default | Description |
|---|---|---|
| `--bucket` | `enterprise-ai-docs` | MinIO bucket to scan |
| `--prefix` | None | Folder prefix filter (e.g. `evaluation_Ar/contract`) |
| `--limit` | None | Cap number of documents processed |
| `--clean` | False | Drop and recreate Milvus + ES indexes before ingestion |
| `--run-evals` | False | Trigger Promptfoo evaluations after ingestion |

The script wraps the pipeline in batch metrics (push-gateway), prints a per-document summary table, and optionally runs evaluations.

### Document Pipeline Orchestration

[`document_pipeline.py`](src/services/pipeline/document_pipeline.py) is the core ingestion module.

**`run_pipeline()`** handles the batch loop:
- Connects to Milvus
- Lists MinIO objects filtered by extension (`.pdf`, `.xlsx`, `.txt`) and optional prefix
- If `--clean`, drops and recreates both Milvus collection and ES index, and removes Postgres registry rows for target documents to avoid false duplicate detection on re-runs
- Downloads and processes documents in parallel via `ThreadPoolExecutor` with `PIPELINE_WORKERS` workers (default: 4)

**`process_document()`** handles a single document end-to-end (12 steps):

1. **Extract chunks** via `_extract_chunks()` — dispatches to smart or legacy mode
2. **Normalise chunk shape** — converts smart `Chunk` objects to legacy `LegacyChunk` adapter objects
3. **Detect language** from first text chunk via Elasticsearch's `detect_language()`
4. **Compute content hash** (SHA-256 of normalised full text) and run **exact-duplicate check** — aborts early if identical document already exists
5. **PII scan** — scans each chunk independently; aggregates category counts; sets `sensitivity_level = "confidential"` if any PII is found
6. **Batch-embed** all chunk texts (sentence-transformers, 384-dim, batch size 32)
7. **Register document** in Postgres with placeholder enrichment fields (`doc_type="other"`, `keywords=[]`, etc.)
8. **Log non-blocking duplicate warning** (semantic similarity check via Milvus)
9. **Insert embeddings** into Milvus
10. **Index chunks** in Elasticsearch
11. **Complete pipeline run** and log `ingested` audit event
12. **Dispatch async enrichment** via `enrich_document_task.delay()` — returns immediately

### File Extraction

#### PDF ([`pdf_extractor.py`](src/multimodal/documents/pdf_extractor.py))
- Uses `pypdf` for direct text extraction per page
- Falls back to `pytesseract` OCR (Arabic + English: `ara+eng`) for pages with fewer than 50 characters of digital text
- CMYK images are converted to RGB before OCR to handle compressed Arabic PDFs
- Chunks extracted text using word-window splitting (500 words, 50-word overlap)

#### Excel ([`excel_extractor.py`](src/multimodal/documents/excel_extractor.py))
- Extracts per-sheet tabular data
- Referenced by both legacy and smart chunking paths

#### Plain Text
- Decoded as UTF-8, then word-window chunked (500 words, 50 overlap) with filename-hinted doc type detection

### Content-Aware Chunking

When `CHUNKING_MODE=smart` (default), [`ChunkingOrchestrator`](src/services/chunking/orchestrator.py) routes documents to the correct chunker based on `doc_type` and `source_type`:

| Document Type | Chunker |
|---|---|
| `policy`, `contract` | `LegalChunker` |
| `transcript` | `MeetingChunker` |
| `spreadsheet` / XLSX | `SpreadsheetChunker` |
| `slides` / PPTX | `SlideChunker` |
| `report`, `memo`, `internal_communication` | `ReportChunker` |
| Unknown / fallback | `FallbackTokenChunker` |

The orchestrator reads per-doc-type `max_tokens`, `min_tokens`, and `overlap_fraction` from `config/chunking_policy.yaml`. After chunking, `build_hierarchy()` optionally groups micro-chunks into sections and generates LLM summaries at section and document level (controlled by `HIERARCHICAL_SUMMARIZE=true`).

---

## Document Enrichment (E-Library Core)

### PII Scanning

[`src/services/pii/scanner.py`](src/services/pii/scanner.py) uses regex patterns to detect:

| Category | Examples |
|---|---|
| `ssn` | US Social Security Numbers |
| `credit_card` | Visa, Mastercard, Amex, Discover |
| `iban_sa` | Saudi IBANs (SA + 22 chars) |
| `iban` | Generic IBAN (international) |
| `national_id_sa` | Saudi/GCC 10-digit national IDs |
| `passport` | International passport numbers |
| `phone_intl` | International phone numbers |
| `phone_us` | US format phone numbers |
| `email` | Email addresses |

Patterns are applied in priority order; overlapping matches are skipped. The pipeline scans each chunk independently to avoid allocating large joined strings. Documents with any PII hit are automatically promoted to `sensitivity_level = "confidential"` before the LLM enrichment runs, ensuring RBAC gates access correctly before the async task completes.

### Content Hashing & Deduplication

[`deduplicator.py`](src/services/elibrary/deduplicator.py) provides two detection layers:

**Exact duplicate** (`find_exact_duplicate`):
- SHA-256 hash of whitespace-normalised full text stored in Postgres
- O(1) indexed lookup
- If matched before embedding, the document is rejected immediately with status `exact_duplicate` — no expensive embedding or indexing is done

**Semantic duplicate** (`find_semantic_duplicates`):
- Averages all chunk embeddings for the document into a single document vector
- Searches Milvus for other documents whose chunk embeddings exceed `SEMANTIC_DUP_THRESHOLD` (default: 0.97 cosine similarity)
- Results are logged as warnings but do **not** block ingestion — near-duplicates are allowed, only exact duplicates are rejected

### Async Enrichment via Celery

[`src/workers/document_enrichment.py`](src/workers/document_enrichment.py) defines `enrich_document_task`:

- Queue: `enrichment`
- Rate limit: `1/m` (max 1 enrichment per minute) — keeps Ollama available for live search queries
- Soft time limit: 300 seconds
- Max retries: 2 (60-second retry delay)
- On success: updates all enrichment fields in the Postgres `documents` table and triggers compliance tagging
- On failure: retries via Celery retry mechanism; final failure is logged with exception details

### Analyser: Classification + Summarisation

[`src/services/elibrary/analyser.py`](src/services/elibrary/analyser.py) is the central enrichment engine.

#### Phase 1 — Classification

A single Ollama LLM call on the **first 6,000 characters** of the document returns:

- **`doc_type`**: one of `policy`, `report`, `contract`, `memo`, `spreadsheet`, `slides`, `other`
- **`sensitivity_level`**: one of `public`, `internal`, `confidential`, `restricted`

The LLM is instructed to return valid JSON only. The parser has three recovery layers:
1. Direct `json.loads`
2. Auto-close truncated JSON (adds missing `]` and `}` characters)
3. Regex extraction of individual fields as a final fallback

#### Phase 2 — Summarisation

Strategy is selected by content type and length:

| Condition | Strategy | Description |
|---|---|---|
| `numeric_profile` present | Numeric | Sends spreadsheet profile string to LLM |
| Text quality < 15% alphanumeric | Skip | Returns `None` — garbled OCR is not summarised |
| `len(text) ≤ STUFF_MAX_CHARS` (default 12,000) | Stuff | Full document in a single LLM call |
| `len(text) > STUFF_MAX_CHARS` | Refine | Iterative section-by-section refinement |

**Stuff strategy**: sends entire text in one call, `max_tokens=200`, returns a 4–6 sentence English summary. Arabic-dominant documents use a stricter system prompt enforcing English-only output.

**Refine strategy**: splits text into sections (default 3,000 chars, up to 15 steps), generates an initial summary from the first section, then iteratively updates it with each subsequent section. Failures on individual steps are logged as warnings but do not abort — the last successful summary is kept.

The `_llm()` helper temporarily overrides `LLM_MODEL` to `DOC_LLM_MODEL` (`qwen2.5:3b` by default) and restores the original value after the call, isolating document enrichment from the main RAG query LLM.

#### Spreadsheet Fast Path

When `numeric_profile` is provided (Excel files with >70% numeric tokens), the analyser skips LLM classification entirely and uses hardcoded `doc_type="spreadsheet"` and `sensitivity_level="internal"`, with keywords derived from the profile string rather than KeyBERT.

### Keyword Extraction (KeyBERT)

[`src/services/elibrary/keyword_extractor.py`](src/services/elibrary/keyword_extractor.py):

- Reuses the existing `paraphrase-multilingual-MiniLM-L12-v2` sentence-transformer singleton — no additional download needed
- Processes up to `KEYBERT_MAX_CHARS` (default 30,000) characters
- Extracts `KEYBERT_TOP_N` (default 10) keywords/bigrams using MMR (Maximal Marginal Relevance) with diversity=0.5 to avoid near-duplicate terms
- Deterministic, fast (~50–200ms), multilingual, and cannot hallucinate — all keywords are actual phrases from the document text

### Named Entity Recognition (GLiNER)

[`src/services/elibrary/entity_extractor.py`](src/services/elibrary/entity_extractor.py):

- Model selection based on Arabic ratio of text:
  - Arabic-dominant (>20% Arabic characters): `NAMAA-Space/gliner_arabic-v2.1`
  - Other: `urchade/gliner_multi-v2.1`
- Both models can be loaded from local paths (air-gapped deployment via `/models/` directory)
- Processes the **first 2,000 characters** (entity density is highest in document headers — titles, parties, dates, signatories)
- Entity types: `person`, `organization`, `location`, `date`, `regulation`, `law`, `product`, `currency`
- Threshold: 0.5 confidence score
- Returns deduplicated list of entity strings; returns `[]` on any failure (graceful degradation)

### Spreadsheet Profiler

[`src/services/elibrary/spreadsheet_profiler.py`](src/services/elibrary/spreadsheet_profiler.py):

- Uses `openpyxl` directly (no pandas version dependency)
- Profiles up to 8 sheets per workbook
- Per sheet: detects header row, lists column names, detects date ranges, computes min/max/mean for up to 6 numeric columns
- Generates a compact (~300–1,500 character) textual profile instead of sending raw tab-separated numbers to the LLM
- `is_numeric_heavy()` heuristic: if >70% of tokens are numeric, the profiler path is used instead of raw text

---

## Compliance & Retention Tagging

[`src/services/elibrary/compliance_tagger.py`](src/services/elibrary/compliance_tagger.py):

Runs after enrichment completes. Assigns a retention policy from the `retention_policies` table using a scored matching algorithm:

| Score | Match condition |
|---|---|
| 3 | Both `doc_type` AND `sensitivity_level` match |
| 2 | `doc_type` matches only |
| 1 | `sensitivity_level` matches only |
| 0 | No field match — falls back to `standard_internal` policy |

Only policies with `auto_apply=True` are considered. The `expiry_date` is computed as `applied_at + retention_days` (0 = permanent retention). Existing retention records are preserved unless `force=True`. `tag_document_safe()` wraps the operation with exception handling so a tagging failure never propagates to the enrichment task.

A `backfill_untagged()` utility function can retroactively tag all documents that have no retention record.

---

## Storage Layer

| Store | Usage in E-Library |
|---|---|
| **MinIO** (`enterprise-ai-docs`) | Source of truth for raw document bytes |
| **PostgreSQL** (`documents` table) | Document registry: metadata, enrichment fields, content hash, sensitivity level |
| **PostgreSQL** (`document_pipeline_runs`) | Per-document pipeline run tracking (start, complete, fail) |
| **PostgreSQL** (`document_events`) | Audit log: `ingested`, `enriched`, `ingest_failed` events |
| **PostgreSQL** (`document_retention`) | Compliance retention records |
| **Milvus** (`document_chunks`) | 384-dim chunk embeddings for semantic search |
| **Elasticsearch** (`document_chunks`) | BM25 keyword index for hybrid search |

Document IDs are deterministic `uuid5` hashes derived from `title::minio_key`, ensuring the same document always gets the same UUID across runs.

---

## Observability

- **Batch metrics**: `configure_batch_metrics()` records per-document status (`success`, `no_chunks`, `error`) and pushes to the Prometheus push gateway at pipeline completion
- **LLM call logging**: every Ollama call in the analyser is logged via `log_llm_call()` with task type, model, latency, success/failure, and input/output text
- **Audit events**: `log_event()` records `ingested` and `enriched` events in Postgres with full metadata (chunk counts, language, PII categories, enrichment results)
- **Structured logging**: all modules use `logging.getLogger(__name__)` compatible with the platform's structlog/Filebeat pipeline

---

## Configuration Reference

| Environment Variable | Default | Description |
|---|---|---|
| `MINIO_ENDPOINT` | `localhost:9000` | MinIO connection |
| `MINIO_BUCKET` | `enterprise-ai-docs` | Default bucket |
| `CHUNKING_MODE` | `smart` | `smart` or `legacy` |
| `PIPELINE_WORKERS` | `4` | Parallel document workers |
| `HIERARCHICAL_SUMMARIZE` | `false` | Enable section-level LLM summarisation |
| `DOC_LLM_MODEL` | `qwen2.5:3b` | Ollama model for enrichment |
| `DOC_LLM_TEMPERATURE` | `0.1` | LLM temperature for enrichment |
| `DOC_ANALYSIS_ENABLED` | `true` | Toggle all LLM enrichment |
| `ENRICHMENT_ENABLED` | `true` | Toggle Celery enrichment task |
| `STUFF_MAX_CHARS` | `12000` | Stuff/Refine threshold |
| `REFINE_SECTION_CHARS` | `3000` | Characters per refine step |
| `REFINE_MAX_STEPS` | `15` | Max refine iterations |
| `KEYBERT_MAX_CHARS` | `30000` | Text limit for KeyBERT |
| `KEYBERT_TOP_N` | `10` | Keywords to extract |
| `GLINER_ENABLED` | `true` | Toggle GLiNER NER |
| `GLINER_MAX_CHARS` | `2000` | Text limit for GLiNER |
| `GLINER_THRESHOLD` | `0.5` | NER confidence threshold |
| `GLINER_MULTI_MODEL` | `/models/urchade/gliner_multi-v2.1` | Multilingual GLiNER path |
| `GLINER_ARABIC_MODEL` | `/models/NAMAA-Space/gliner_arabic-v2.1` | Arabic GLiNER path |
| `SEMANTIC_DUP_THRESHOLD` | `0.97` | Cosine similarity for near-duplicate detection |

---

## Data Flow Diagram

```
Document (PDF/XLSX/TXT) in MinIO
         │
         ▼
   Extract text + OCR
   (pypdf + pytesseract)
         │
         ▼
   Content-aware chunking
   (ChunkingOrchestrator)
         │
         ├─────────────────────────────────────────────┐
         ▼                                             │
   SHA-256 content hash                               │
   Exact-duplicate check (Postgres)                   │
   ─── REJECT if exact duplicate ───────────────────► X
         │
         ▼
   PII scan (per chunk, regex)
   → sensitivity_level = "confidential" if PII found
         │
         ▼
   Sentence-transformer embeddings (384-dim, batch=32)
         │
         ▼
   Register document in Postgres
   (placeholder: doc_type="other", keywords=[], ...)
         │
         ├──────────────────────┐
         ▼                      ▼
   Insert → Milvus         Index → Elasticsearch
   (document_chunks)       (document_chunks)
         │
         ▼
   Log audit event "ingested"
         │
         ▼
   Dispatch enrich_document_task → Celery queue
         │
         ▼ (async, rate-limited 1/min)
   ┌─────────────────────────────────────────────┐
   │  enrich_document_task (Celery worker)       │
   │                                             │
   │  analyse_document()                         │
   │    ├─ Spreadsheet? → profile_excel()        │
   │    │   └─ Numeric profile summarisation     │
   │    │                                        │
   │    ├─ LLM Classification (first 6k chars)   │
   │    │   └─ doc_type, sensitivity_level       │
   │    │                                        │
   │    ├─ KeyBERT keywords (up to 30k chars)    │
   │    │                                        │
   │    ├─ GLiNER NER (first 2k chars)           │
   │    │                                        │
   │    └─ LLM Summarisation                     │
   │        ├─ Stuff (≤12k chars)                │
   │        └─ Refine (>12k chars)               │
   │                                             │
   │  Update Postgres document record            │
   │  Assign retention policy (compliance tag)   │
   │  Log audit event "enriched"                 │
   └─────────────────────────────────────────────┘
```

---

## Key Design Decisions

**Non-blocking enrichment**: Documents are searchable immediately after chunk embedding. LLM enrichment (which takes 5–60 seconds depending on document length and Ollama load) runs asynchronously via Celery. This prevents slow LLM calls from blocking ingestion throughput.

**Rate-limited enrichment queue**: The `enrich_document_task` is rate-limited to 1 per minute to keep Ollama responsive for live search queries. During batch ingestion of many documents, enrichment tasks queue up and drain gradually.

**Dedicated enrichment model**: `DOC_LLM_MODEL` defaults to `qwen2.5:3b` rather than the search query model. The `_llm()` helper temporarily overrides `LLM_MODEL` per call, isolating enrichment from the search path without requiring separate Ollama instances.

**NLP-first extraction over LLM for keywords and entities**: KeyBERT and GLiNER are deterministic, fast, cannot hallucinate, and run on more of the document (30k and 2k chars respectively) than classification (6k chars). They replace what would otherwise be three separate LLM calls.

**Spreadsheet profiling bypass**: Sending raw numeric tables to an LLM produces poor summaries. The profiler generates a structured human-readable description that the LLM can summarise accurately.

**Two-tier duplicate detection**: Exact hash matches block re-ingestion entirely (prevents wasted compute). Semantic near-duplicates are logged as warnings but allowed through — similar documents may have legitimate differences.

**Sensitivity pre-classification by PII**: The pipeline sets `sensitivity_level = "confidential"` before LLM enrichment runs, ensuring RBAC restrictions are applied immediately for documents containing personal data. The LLM may later refine this to `restricted` if warranted.

**Deterministic document UUIDs**: Using `uuid5(namespace, title::minio_key)` means the same file always generates the same UUID, making re-ingestion idempotent at the Postgres level (upsert by `minio_key`).
