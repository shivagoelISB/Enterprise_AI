# Chunking & Evaluation Framework

Production-quality, content-aware chunking and evaluation framework for the Enterprise AI Search platform. Supports Arabic + English multilingual documents across policies, contracts, reports, memos, spreadsheets, slides, and meeting transcripts.

## Architecture

```
src/services/
├── chunking/
│   ├── models.py          # Document, Chunk, StructureMetadata
│   ├── base.py            # BaseChunker interface + ChunkingConfig
│   ├── utils.py           # Tokenisation, Arabic normalisation, sentence splitting
│   ├── legal.py           # LegalChunker — clause-aware (policies, contracts)
│   ├── report.py          # ReportChunker — heading-aware (reports, memos)
│   ├── spreadsheet.py     # SpreadsheetChunker — table→text conversion
│   ├── slides.py          # SlideChunker — one slide per chunk
│   ├── meeting.py         # MeetingChunker — speaker-turn-aware
│   ├── fallback.py        # FallbackTokenChunker — generic token window
│   ├── orchestrator.py    # Routes documents to the correct chunker
│   └── validation.py      # Structural, governance, and quality checks
├── evaluation/
│   ├── models.py          # BenchmarkRecord, StrategyScorecard, MetricValue
│   ├── metrics.py         # 5 evaluation dimensions (structural, retrieval, RAG, governance, ops)
│   ├── benchmark.py       # Synthetic benchmark dataset (6 doc types)
│   ├── runner.py          # EvaluationRunner — score & rank strategies
│   ├── reporting.py       # Scorecard tables, CSV export, pretty-print
│   └── db.py              # SQLAlchemy models for PostgreSQL logging
config/
├── chunking_policy.yaml   # Per-doc-type token limits and overlap settings
└── evaluation_weights.yaml # Dimension weights for scoring
```

## Quick Start

### Chunk a document
```python
from src.services.chunking.models import Document, DocType, SourceType
from src.services.chunking.orchestrator import ChunkingOrchestrator

doc = Document(
    doc_id="doc-001",
    source_type=SourceType.PDF,
    doc_type=DocType.POLICY,
    title="Data Protection Policy",
    language="en",
    text="1. Definitions. ...\n2. Scope. ...",
)

orchestrator = ChunkingOrchestrator()
result = orchestrator.process(doc)

for chunk in result.chunks:
    print(chunk.chunk_id, chunk.clause_id, chunk.token_count)
```

### Run evaluation
```bash
# Scorecard on built-in benchmarks
python run_evaluation.py

# Compare specific strategies
python run_evaluation.py --strategies legal,report,fallback_token

# Export to CSV
python run_evaluation.py --csv results/scorecard.csv

# Log to PostgreSQL
python run_evaluation.py --log-db
```

### CLI chunking
```bash
# Chunk a file
python run_chunking.py --file doc.txt --doc-type policy --output chunks.json

# Run benchmark dataset
python run_chunking.py --benchmark
```

### API endpoint
```
POST /api/evals/chunking/run
Body: {"strategies": ["legal", "report", "fallback_token"], "log_db": true}
```

## Routing Logic

| Document Type | Chunker | Fallback |
|---|---|---|
| policy, contract | LegalChunker | FallbackTokenChunker |
| report, memo, internal_communication | ReportChunker | FallbackTokenChunker |
| spreadsheet (xlsx) | SpreadsheetChunker | — |
| slides (pptx) | SlideChunker | FallbackTokenChunker |
| transcript | MeetingChunker | FallbackTokenChunker |
| other | FallbackTokenChunker | — |

## Evaluation Dimensions

| Dimension | Weight | Metrics |
|---|---|---|
| Retrieval quality | 0.35 | Recall@k, Precision@k, MRR, nDCG, hit_rate |
| Structural quality | 0.20 | avg_tokens, pct_small/large, sentence_breaks |
| RAG usefulness | 0.20 | citation_traceability, context_completeness, self_containment |
| Governance traceability | 0.15 | doc_trace, page/time refs, section/speaker context |
| Operational efficiency | 0.10 | processing time, storage estimate, embedding calls |

Weights are configurable in `config/evaluation_weights.yaml`.

## Changing Strategy Weights

Edit `config/evaluation_weights.yaml`:
```yaml
weights:
  retrieval_quality: 0.35
  structural_quality: 0.20
  rag_usefulness: 0.20
  governance_traceability: 0.15
  operational_efficiency: 0.10
```

## Adding a New Chunker

1. Create `src/services/chunking/my_chunker.py`
2. Subclass `BaseChunker` and implement `chunk(document) -> list[Chunk]`
3. Register in `orchestrator.py`:
   - Add to `_DOC_TYPE_ROUTES` or `_SOURCE_TYPE_ROUTES`
   - Add to `_chunker_by_name` lookup
4. Optionally add doc-type config to `config/chunking_policy.yaml`

## Arabic Support

- Automatic language detection (`ar`, `en`, `mixed`)
- Arabic normalisation: diacritics stripping, Alef variants, Teh-Marbuta, Tatweel removal
- Arabic legal heading detection (المادة, الباب, الفصل, البند)
- Arabic clause numbering (Eastern Arabic numerals ٠-٩)
- Arabic sentence boundary detection
- Original text preserved in `Chunk.original_text` for traceability

## Tests

```bash
pytest tests/unit/test_chunking.py tests/unit/test_evaluation.py -v
```
