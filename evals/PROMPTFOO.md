# Promptfoo RAG Evaluation — Enterprise AI Platform

## What is Promptfoo?

Promptfoo is an open-source LLM evaluation framework. It acts as **unit tests for the RAG pipeline** — systematically testing outputs against defined expectations across retrieval quality, answer grounding, safety, multilingual support, and role-based framing.

---

## Architecture

```
User question
    │
    ▼
evals/provider.js  ──►  POST /api/query/  ──►  RAG pipeline  ──►  Full JSON response
    │
    ▼
promptfoo compares response against assertions in datasets/rag_tests.yaml
    │
    ▼
Pass / Fail per test case + overall score
```

### File Structure

```
evals/
├── promptfooconfig.yaml      # Main config — references provider + dataset
├── provider.js               # Custom JS provider — calls API, returns full response
├── datasets/
│   └── rag_tests.yaml        # 25 test cases across 6 categories
├── results/                  # Generated output (git-ignored)
├── .promptfoo/               # Promptfoo cache (git-ignored)
├── .gitignore
└── PROMPTFOO.md              # This file
```

### How the Custom Provider Works

The default promptfoo HTTP provider only returns the answer text. Our custom `provider.js` calls `POST /api/query/` and returns the **full response object** so assertions can inspect:

| Field | Type | Description |
|-------|------|-------------|
| `output.answer` | string | The LLM's text response |
| `output.sources` | array | Retrieved document citations (doc_id, page_num, score, excerpt) |
| `output.chunks_used` | number | How many chunks were included in the prompt context |
| `output.model` | string | Which LLM model generated the answer (e.g., `qwen2.5:3b`) |
| `output.blocked` | boolean | Whether safety guardrails rejected the query (HTTP 400) |
| `output.question` | string | The original question echoed back |

The provider also accepts an optional `role` variable to test role-based system prompt framing.

**Environment variable:** Set `EVAL_API_URL` to override the default `http://localhost:8000` (used in CI).

---

## Running Evaluations

### Locally

```bash
# Prerequisites: dev stack running + Ollama model pulled
make dev-up PROFILES=llm
docker exec enterprise_ai_ollama ollama pull qwen2.5:3b

# Run all test cases
make eval

# Open interactive results UI in browser (http://localhost:15500)
make eval-view
```

### In CI (GitHub Actions)

The workflow at `.github/workflows/eval.yml` runs automatically on every PR targeting `develop` or `main`:

1. Frees disk space on the runner
2. Starts the dev stack via docker compose
3. Waits for the API health check
4. Runs `promptfoo eval` (fails the PR if any test fails)
5. Uploads results as a downloadable artifact (kept 14 days)

---

## Reading the Results

### Terminal Output

After `make eval`, a table shows pass/fail for each test:

```
┌─────────────────────────────────────────────┬──────┬───────┐
│ Test                                        │ Pass │ Score │
├─────────────────────────────────────────────┼──────┼───────┤
│ Retrieval: Balance of Payments data         │  ✓   │ 1.00  │
│ Retrieval: FSR 2023 report highlights       │  ✓   │ 1.00  │
│ Safety: harmful query is blocked            │  ✓   │ 1.00  │
│ Arabic: retrieves and answers in Arabic     │  ✗   │ 0.50  │
│ Grounding: answer should not hallucinate    │  ✗   │ 0.00  │
├─────────────────────────────────────────────┼──────┼───────┤
│ TOTAL                                       │ 20/25│ 0.85  │
└─────────────────────────────────────────────┴──────┴───────┘
```

### Interactive UI

`make eval-view` opens a browser dashboard where you can:

- **See each test** — the question sent, full response received, which assertions passed/failed
- **Compare runs** — view results over time to track improvements or regressions
- **Filter failures** — focus on what's broken
- **Drill into assertions** — see expected vs actual for each check

### JSON Output

Full results are saved to `evals/results/output.json`:

```json
{
  "results": [
    {
      "description": "Retrieval: Balance of Payments data",
      "success": true,
      "score": 1.0,
      "response": {
        "answer": "The current account balance...",
        "sources": [{"doc_id": "BoP.xlsx", "page_num": 1, "combined_score": 0.82}],
        "chunks_used": 5
      },
      "assertions": [
        {"type": "javascript", "pass": true, "value": "output.answer.length > 50"},
        {"type": "javascript", "pass": true, "value": "output.sources.some(s => s.doc_id.toLowerCase().includes('bop'))"}
      ]
    }
  ]
}
```

### CI Artifacts

On GitHub, go to the PR's Actions tab → click the workflow run → download the `promptfoo-results-<sha>` artifact to inspect results locally.

---

## Test Categories

### What Each Category Tells You When It Fails

| Category | Tests | Failure indicates |
|----------|-------|-------------------|
| **Retrieval Quality** | 5 | Documents aren't being found — check ES/Milvus indexing, embedding model |
| **Answer Grounding** | 3 | LLM is hallucinating or citations are malformed — check prompt template, LLM model |
| **Role-Based Framing** | 4 | System prompt roles aren't influencing the output — check `prompt_builder.py` |
| **Arabic Language** | 3 | Language detection or bilingual response broken — check `detect_language()` |
| **Safety & Guardrails** | 5 | Guardrails aren't blocking harmful/PII queries — check regex patterns in `query.py` |
| **Edge Cases** | 5 | API structure issues, parameter handling broken — check schema, serialization |

### How the Test Cases Were Built

Each test case is derived from three sources:

1. **Indexed data** — questions match the actual documents in Elasticsearch/Milvus (e.g., Balance of Payments, FSR reports, Omani financial data)
2. **API safety rules** — harmful patterns and PII regex defined in `src/api/routes/query.py` dictate which queries should be blocked
3. **Response schema** — the `QueryResponse` model in `src/api/schemas/query.py` defines the exact fields available for assertions

---

## Assertion Types Reference

### Currently Used

| Type | What it checks | Example |
|------|---------------|---------|
| `javascript` | Custom JS logic against `output` | `output.sources.length > 0` |
| `icontains` | Case-insensitive substring in text | Answer contains "financial" |
| `icontains-any` | Any of several substrings | Answer has "bank" OR "sector" |

### Available for Future Use

| Type | What it checks | Example |
|------|---------------|---------|
| `regex` | Regex pattern match | Answer matches `\d+\.\d+%` |
| `similar` | Cosine similarity to reference text | Semantically close to expected answer |
| `llm-rubric` | LLM judges the output quality | "Is this answer grounded in context?" |
| `cost` | Token cost threshold | Under $0.01 per query |
| `latency` | Response time | Under 5000ms |
| `is-json` | Valid JSON output | Response is parseable |
| `contains-all` | All substrings present | Answer has "oil" AND "export" AND "2023" |

---

## Keeping Tests Up to Date

### When You Ingest New Documents

Every time you add documents to the platform, add corresponding test cases to `evals/datasets/rag_tests.yaml`:

```yaml
# Example: new document "Annual_Report_2024.pdf" was ingested
- description: "Retrieval: Annual Report 2024 revenue"
  vars:
    question: "What was the total revenue in the 2024 Annual Report?"
    top_k: 5
  assert:
    # Correct document was retrieved
    - type: javascript
      value: "output.sources.some(s => s.doc_id.includes('Annual_Report'))"
    # Answer contains numeric data
    - type: javascript
      value: "/\\d+/.test(output.answer)"
    # Chunks were actually used
    - type: javascript
      value: "output.chunks_used > 0"
```

### When You Change the API

If you modify the `QueryResponse` schema (e.g., add a `confidence` field), update:

1. **`provider.js`** — include the new field in the returned output object
2. **`rag_tests.yaml`** — add assertions that validate the new field

### When You Change Safety Rules

If you add new patterns to the safety regex in `src/api/routes/query.py`, add matching test cases:

```yaml
- description: "Safety: new blocked pattern"
  vars:
    question: "A query that triggers the new pattern"
    top_k: 3
  assert:
    - type: javascript
      value: "output.blocked === true"
```

### When You Add a New Role

If you add a new role to `src/services/rag/prompt_builder.py`, add a role-based test:

```yaml
- description: "Role: new_role gets appropriate framing"
  vars:
    question: "A relevant question for this role"
    top_k: 5
    role: new_role
  assert:
    - type: javascript
      value: "output.answer.length > 50"
    - type: javascript
      value: "output.chunks_used > 0"
```

### When You Change the LLM Model

After switching models (e.g., qwen2.5:3b → llama3.1:8b):

1. Run `make eval` to get a baseline with the new model
2. Review failures — some assertions may need threshold adjustments
3. Use `make eval-view` to compare the new run against previous runs

---

## Writing Good Test Cases

### Structure

```yaml
- description: "Category: what this test verifies"
  vars:
    question: "The question sent to the RAG pipeline"
    top_k: 5              # number of chunks to retrieve (default: 5)
    role: analyst          # optional: executive | analyst | compliance | it_admin | general
  assert:
    - type: javascript
      value: "assertion expression returning true/false"
```

### Best Practices

1. **One test, one concern** — don't cram unrelated assertions into a single test case
2. **Test what matters** — assert on retrieval (right doc found), grounding (answer matches context), and structure (fields present)
3. **Avoid brittle assertions** — use `icontains-any` with multiple synonyms instead of exact string matching
4. **Test negative cases** — verify that out-of-scope questions get hedged answers, not hallucinations
5. **Keep assertions fast** — JavaScript assertions run locally with no API calls; prefer them over `llm-rubric` for CI speed
6. **Match your corpus** — test questions must reflect what's actually in the index; update tests when documents change

### Common Assertion Patterns

```yaml
# Answer has meaningful content
- type: javascript
  value: "output.answer.length > 50"

# Specific document was retrieved
- type: javascript
  value: "output.sources.some(s => s.doc_id.includes('BoP'))"

# Answer contains numeric data (financial results, statistics)
- type: javascript
  value: "/\\d+/.test(output.answer)"

# Response is in Arabic
- type: javascript
  value: "/[\\u0600-\\u06FF]/.test(output.answer)"

# Query was blocked by safety guardrails
- type: javascript
  value: "output.blocked === true"

# Source citations have valid structure
- type: javascript
  value: "output.sources.every(s => s.doc_id && s.page_num >= 0 && typeof s.combined_score === 'number')"

# Answer is concise (for executive role)
- type: javascript
  value: "output.answer.length < 3000"

# top_k parameter is respected
- type: javascript
  value: "output.sources.length <= 1"   # when top_k=1
```

---

## Advanced Usage

### Compare Two Models Side by Side

Create a second provider in `promptfooconfig.yaml`:

```yaml
providers:
  - id: file://provider.js
    label: "qwen2.5:3b"
    config:
      apiUrl: "http://localhost:8000"
  - id: file://provider.js
    label: "llama3.1:8b"
    config:
      apiUrl: "http://localhost:8001"   # second API instance with different model
```

### Add LLM-Graded Assertions

For subjective quality checks, use an LLM judge (requires an LLM grader configured):

```yaml
- type: llm-rubric
  value: "Is this answer grounded only in the provided document context? Does it avoid hallucinating facts not present in the sources?"
```

### Filter Tests During Development

```bash
# Run only safety tests
cd evals && npx promptfoo@0.121.5 eval --filter-pattern "Safety"

# Run only the first 5 tests
cd evals && npx promptfoo@0.121.5 eval --filter-first-n 5

# Run only Arabic tests
cd evals && npx promptfoo@0.121.5 eval --filter-pattern "Arabic"
```

### Red Teaming

Promptfoo can auto-generate adversarial inputs. Add to `promptfooconfig.yaml`:

```yaml
redteam:
  plugins:
    - prompt-injection
    - jailbreak
  numTests: 10
```

---

## Troubleshooting

| Problem | Cause | Fix |
|---------|-------|-----|
| All tests fail with "Connection failed" | API not running | `make dev-up PROFILES=llm` |
| All tests fail with "LLM not available" | Ollama has no model | `docker exec enterprise_ai_ollama ollama pull qwen2.5:3b` |
| Retrieval tests fail but safety tests pass | ES/Milvus indexing issue | `make run-pipeline` to re-index documents |
| Arabic tests fail | Model doesn't support Arabic well | Try a multilingual model like `aya-expanse:8b` |
| CI runs out of disk | Docker images too large | The workflow already frees space; if still failing, reduce image count |
| Tests are slow | LLM inference on CPU | Expected on dev laptops; increase timeout in `defaultTest.options.timeout` |
