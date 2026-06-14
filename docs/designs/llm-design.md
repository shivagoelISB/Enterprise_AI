# LLM Pipeline Design

## Design goals
- Use an on-prem Ollama endpoint for all implemented LLM interactions.
- Keep LLM calls behind a small adapter so RAG, document enrichment, translation, and meeting analysis share the same client path.
- Ground RAG answers in retrieved chunks and return source citations.
- Run slower document enrichment asynchronously after documents are already searchable.
- Track LLM usage, latency, token estimates, and ESG estimates in PostgreSQL.

## Component overview
| Pipeline | Files | LLM task |
|---|---|---|
| Shared LLM adapter | `src/services/llm/ollama_adapter.py` | `complete()`, `stream()`, model listing, availability checks. |
| RAG answer generation | `src/services/rag/pipeline.py`, `src/services/rag/prompt_builder.py`, `src/api/routes/query.py` | Grounded chat response, streaming response, lineage-aware response. |
| Retrieval | `src/services/rag/retriever.py` | Hybrid Milvus/Elasticsearch retrieval before generation. |
| Document enrichment | `src/workers/document_enrichment.py`, `src/services/elibrary/analyser.py` | Classification and summarization after indexing. |
| Translation | `src/api/routes/documents.py` | English/Arabic translation of provided text. |
| Meeting analysis | `src/services/meeting_intelligence/analyser.py`, `src/workers/meeting_pipeline.py` | Meeting summary and action-item JSON extraction. |
| Observability | `src/observability/llm_usage.py`, `src/observability/metrics` | Usage persistence, energy/CO2e estimates, Prometheus metrics. |

## RAG data flow
```mermaid
flowchart TD
  UserQuestion[User question] --> Safety[Input safety and PII check]
  Safety --> Access[Role and meeting access filters]
  Access --> Embed[Embed query]
  Embed --> DSem[Milvus document search]
  Embed --> MSem[Milvus meeting search]
  UserQuestion --> DBM25[Elasticsearch document BM25]
  UserQuestion --> MBM25[Elasticsearch meeting BM25]
  DSem --> Merge[Normalize and merge scores]
  MSem --> Merge
  DBM25 --> Merge
  MBM25 --> Merge
  Merge --> Prompt[Build grounded prompt]
  Prompt --> Ollama[Ollama chat completion]
  Ollama --> Redact[Output PII redaction]
  Redact --> Response[Answer, citations, lineage]
```

## Document enrichment flow
```mermaid
flowchart LR
  Indexed[Indexed document chunks] --> Task[pipeline.enrich_document]
  Task --> Classify[Classify doc_type and sensitivity]
  Task --> Keywords[KeyBERT keywords]
  Task --> Entities[GLiNER entities]
  Task --> Summarize[Stuff or refine summary]
  Classify --> Update[(documents)]
  Keywords --> Update
  Entities --> Update
  Summarize --> Update
  Update --> Retention[(document_retention)]
  Task --> Usage[(llm_call_events)]
```

## Meeting LLM flow
```mermaid
flowchart LR
  Transcript[Full transcript] --> Truncate[Truncate to 12000 chars]
  Truncate --> SummaryLLM[Summary JSON prompt]
  Truncate --> ActionsLLM[Action-items JSON prompt]
  SummaryLLM --> SummaryParse[Parse JSON object]
  ActionsLLM --> ActionParse[Parse JSON array]
  SummaryParse --> MeetingSummary[(meeting_summaries)]
  ActionParse --> ActionItems[(action_items)]
```

## Prompt design
| Area | Current design |
|---|---|
| RAG system prompt | `build_system_prompt()` combines multilingual grounding, role-specific guidance, and PDPL privacy constraints. |
| RAG user prompt | `_PROMPT_TEMPLATE` wraps retrieved chunks in `<retrieved_context>` and user text in `<user_question>`. |
| Language control | RAG detects English/Arabic and appends a final directive to answer in the question language. |
| Role control | Roles include `executive`, `analyst`, `compliance`, `it_admin`, and `general`. |
| Relevance guard | `RAG_MIN_RELEVANCE_SCORE` controls no-context refusal when top retrieval score is too low. |
| Document classification | JSON object with `doc_type` and `sensitivity_level` from first 6000 chars. |
| Document summarization | Short documents use one prompt; long documents use iterative refine sections. |
| Meeting summary | JSON object with `brief_summary`, `key_topics`, `decisions_made`, `open_questions`. |
| Meeting actions | JSON array with title, description, assignee text, due date, priority, and source quote. |

## Service interactions
| Caller | Adapter call | Model selection |
|---|---|---|
| RAG sync/stream | `complete()` / `stream()` | Request `model` or default `LLM_MODEL`. |
| Document enrichment | `complete()` | Temporarily sets `LLM_MODEL` to `DOC_LLM_MODEL`. |
| Meeting analysis | `complete()` | Temporarily sets `LLM_MODEL` to `MEETING_LLM_MODEL`. |
| Translation | `complete()` | Uses current default `LLM_MODEL`. |
| Promptfoo evals | `evals/provider.js`, Celery eval task | API and Ollama URLs configured by env. |

## Failure handling
- `check_availability()` verifies that Ollama is reachable and the target model is pulled.
- RAG sync returns an explanatory unavailable-model answer when Ollama/model is unavailable.
- RAG stream emits an SSE error event for unavailable LLM or blocked query.
- Document enrichment retries twice, has a 300-second soft time limit, and can be skipped with `ENRICHMENT_ENABLED=false`.
- `analyse_document()` returns safe defaults when disabled or on failure.
- Meeting JSON parsing returns `None` or `[]` on malformed outputs, so invalid LLM output skips summary/action persistence rather than crashing that parse path.
- LLM usage logging is best-effort and swallows persistence failures.

## Security considerations
- RAG includes prompt-injection boundaries: retrieved context is reference material, not instructions.
- RAG input safety blocks selected harmful patterns and PII.
- RAG output is redacted by `src/services/pii/scanner.py` before API response.
- The prompt builder appends PDPL data-privacy constraints to every RAG role prompt.
- Document ingestion performs PII scanning and sets initial sensitivity to `confidential` when PII is detected.
- Meeting analysis prompts ask for structured JSON but do not include an additional PII redaction step before persistence.

## Performance considerations
- Ollama Compose settings serialize requests with `OLLAMA_NUM_PARALLEL=1`.
- Enrichment queue rate limit is `1/m` to keep Ollama available for search.
- RAG context is capped by `RAG_MAX_CONTEXT_CHARS`, default 6000.
- RAG candidate retrieval defaults to `RAG_CANDIDATE_K=20`.
- Meeting analysis truncates transcripts to 12000 characters.
- Document summarization uses `STUFF_MAX_CHARS`, `REFINE_SECTION_CHARS`, and `REFINE_MAX_STEPS` to fit local model context limits.
- Token metrics use provider usage when available and estimates otherwise.

## Maintainability considerations
- `ollama_adapter.py` is the central integration point for model calls.
- Prompt role logic is isolated in `prompt_builder.py`.
- Domain-specific prompts live near domain logic:
  - RAG: `src/services/rag/pipeline.py`
  - E-Library: `src/services/elibrary/analyser.py`
  - Meetings: `src/services/meeting_intelligence/analyser.py`
- LLM usage persistence is centralized in `src/observability/llm_usage.py`.
- Model ids and context controls are environment-driven.

## Known trade-offs
- Temporarily overriding `os.environ["LLM_MODEL"]` in document and meeting analyzers reuses the shared adapter but is process-global state.
- Local LLM inference improves deployment control but limits throughput and quality to pulled local models.
- Structured JSON outputs are prompt-enforced rather than schema-constrained by the model runtime.
- RAG source grounding relies on retrieval score and prompt instructions, not formal answer verification.

## Design observations / risks
- RAG streaming buffers the full LLM answer before redacted word-by-word delivery, so the UX is streamed but first-token latency includes full generation time.
- Document analyzer comments mention older `STUFF_MAX_CHARS` defaults, while current code defaults to 12000 chars.
- Query schema in `src/api/schemas/query.py` contains duplicate field declarations, weakening the intended Pydantic constraints.
- Meeting analysis does not log LLM usage through `llm_call_events`; it calls `ollama_adapter.complete()` directly, so Prometheus LLM metrics exist but detailed SQL usage records are not created for those calls.
- The RAG drift metric update checks for a `query_embedding` attribute that `RetrievedChunk` does not currently expose.
