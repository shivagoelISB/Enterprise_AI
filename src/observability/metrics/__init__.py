"""Prometheus metrics for cost, safety guardrails, and drift monitoring."""

from prometheus_client import Counter, Histogram, Gauge, Info

# ---------------------------------------------------------------------------
# Cost metrics
# ---------------------------------------------------------------------------

LLM_REQUESTS = Counter(
    "enterprise_ai_llm_requests_total",
    "Total LLM requests",
    ["model", "status"],   # status: success | error
)

LLM_TOKENS = Counter(
    "enterprise_ai_llm_tokens_total",
    "Total tokens consumed",
    ["model", "type"],     # type: prompt | completion
)

LLM_LATENCY = Histogram(
    "enterprise_ai_llm_latency_seconds",
    "LLM response latency",
    ["model"],
    buckets=[1, 2, 5, 10, 20, 30, 60, 120],
)

# ---------------------------------------------------------------------------
# Safety / guardrail metrics
# ---------------------------------------------------------------------------

SAFETY_CHECKS = Counter(
    "enterprise_ai_safety_checks_total",
    "Total safety checks performed",
    ["result"],            # result: allowed | blocked
)

SAFETY_FLAGS = Counter(
    "enterprise_ai_safety_flags_total",
    "Safety flag events by category",
    ["category"],          # category: harmful | sensitive | off_topic | pii
)

SAFETY_SCORE = Histogram(
    "enterprise_ai_safety_score",
    "Distribution of safety scores (0=safe, 1=unsafe)",
    buckets=[0.1, 0.2, 0.3, 0.4, 0.5, 0.6, 0.7, 0.8, 0.9, 1.0],
)

# ---------------------------------------------------------------------------
# Drift monitoring metrics
# ---------------------------------------------------------------------------

RAG_RETRIEVAL_SCORE = Histogram(
    "enterprise_ai_rag_retrieval_score",
    "Distribution of top-1 combined retrieval scores per query",
    ["search_type"],       # search_type: semantic | keyword | hybrid
    buckets=[0.1, 0.2, 0.3, 0.4, 0.5, 0.6, 0.7, 0.8, 0.9, 1.0],
)

RAG_CHUNKS_RETURNED = Histogram(
    "enterprise_ai_rag_chunks_returned",
    "Number of chunks returned per query",
    buckets=[0, 1, 2, 3, 5, 10, 20],
)

RAG_NO_RESULTS = Counter(
    "enterprise_ai_rag_no_results_total",
    "Queries that returned zero chunks (potential drift signal)",
)

QUERY_REQUESTS = Counter(
    "enterprise_ai_query_requests_total",
    "Total query requests",
    ["endpoint"],          # endpoint: sync | stream
)

EMBEDDING_DRIFT_SCORE = Gauge(
    "enterprise_ai_embedding_drift_score",
    "Rolling mean cosine similarity of recent query embeddings vs corpus (lower = drift)",
)

# ---------------------------------------------------------------------------
# Prompt drift metrics
# ---------------------------------------------------------------------------

PROMPT_VERSION_INFO = Info(
    "enterprise_ai_prompt_version",
    "Current active prompt fingerprint per role — changes here signal prompt drift",
)

LLM_ANSWER_LENGTH = Histogram(
    "enterprise_ai_llm_answer_length_chars",
    "Distribution of LLM answer lengths in characters — shift in distribution signals drift",
    ["role"],
    buckets=[50, 100, 200, 400, 800, 1600, 3200],
)

RAG_RETRIEVAL_SCORE_BY_ROLE = Histogram(
    "enterprise_ai_rag_retrieval_score_by_role",
    "Retrieval score distribution broken down by user role — detects role-specific degradation",
    ["role"],
    buckets=[0.1, 0.2, 0.3, 0.4, 0.5, 0.6, 0.7, 0.8, 0.9, 1.0],
)

# ---------------------------------------------------------------------------
# Embedding cache metrics
# ---------------------------------------------------------------------------

EMBEDDING_CACHE = Counter(
    "enterprise_ai_embedding_cache_total",
    "Embedding cache lookups by outcome",
    ["result"],   # hit | miss | error
)
