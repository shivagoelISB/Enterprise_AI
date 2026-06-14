import type {
  SourceCitation,
  LineageEdge,
  Document,
  DocumentRetention,
  RetentionPolicy,
  DuplicateMatch,
  EvaluationMeeting,
  ClassificationModelInfo,
  ClassificationModelMetrics,
  ClassificationRunSummary,
  MeetingIntelligenceBreakdownsResponse,
  MeetingIntelligenceExample,
  MeetingIntelligenceRunSummary,
  LlmEsgBreakdown,
  LlmEsgDocumentUsage,
  LlmEsgRunUsage,
  LlmEsgSummary,
  PromptfooBreakdownsResponse,
  PromptfooFailureRow,
  PromptfooRunSummary,
  ChunkingDocumentResult,
  ChunkingMetricComparisonRow,
  ChunkingRunSummary,
  ChunkingStrategySummary,
} from '../types'

const BASE_URL = ''  // proxied via vite to localhost:8000

function authHeaders(): HeadersInit {
  const token = localStorage.getItem('auth_token')
  return token
    ? { 'Content-Type': 'application/json', Authorization: `Bearer ${token}` }
    : { 'Content-Type': 'application/json' }
}

export interface LoginResponse {
  access_token: string
  token_type: string
  username: string
  role: string
  department: string | null
  is_superuser: boolean
}

export async function login(username: string, password: string): Promise<LoginResponse> {
  const res = await fetch(`${BASE_URL}/api/auth/login`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ username, password }),
  })
  if (!res.ok) {
    const err = await res.json().catch(() => ({}))
    throw new Error(err.detail || 'Login failed')
  }
  return res.json()
}

export async function fetchMe(): Promise<{ username: string; role: string; department: string | null; is_superuser: boolean; sensitivity_access: string[] }> {
  const res = await fetch(`${BASE_URL}/api/auth/me`, { headers: authHeaders() })
  if (!res.ok) throw new Error('Not authenticated')
  return res.json()
}

interface MetricsQueryParams {
  taskType?: string
  modelName?: string
  provider?: string
  timeWindow?: string
  limit?: number
}

function metricsQuery(params?: MetricsQueryParams): string {
  const qs = new URLSearchParams()
  if (params?.taskType && params.taskType !== 'all') qs.set('task_type', params.taskType)
  if (params?.modelName && params.modelName !== 'all') qs.set('model_name', params.modelName)
  if (params?.provider && params.provider !== 'all') qs.set('provider', params.provider)
  if (params?.timeWindow && params.timeWindow !== 'all') qs.set('time_window', params.timeWindow)
  if (params?.limit) qs.set('limit', String(params.limit))
  const query = qs.toString()
  return query ? `?${query}` : ''
}

export interface QueryResponse {
  question: string
  answer: string
  sources: SourceCitation[]
  lineage: LineageEdge[]
  chunks_used: number
  model: string | null
}

export async function queryRag(
  question: string,
  topK = 5,
  role: string | null = null,
  sessionId: string | null = null,
  conversationId: string | null = null,
  model: string | null = null,
  searchMode: 'hybrid' | 'lineage' = 'hybrid',
): Promise<QueryResponse> {
  const res = await fetch(`${BASE_URL}/api/query/`, {
    method: 'POST',
    headers: authHeaders(),
    body: JSON.stringify({ question, top_k: topK, role, session_id: sessionId, conversation_id: conversationId, model, search_mode: searchMode }),
  })
  if (!res.ok) throw new Error(`Query failed: ${res.statusText}`)
  return res.json()
}

export async function* queryRagStream(
  question: string,
  topK = 5,
  role: string | null = null,
  sessionId: string | null = null,
  conversationId: string | null = null,
  model: string | null = null,
  searchMode: 'hybrid' | 'lineage' = 'hybrid',
): AsyncGenerator<{ type: string; content?: string | SourceCitation[] | LineageEdge[] }> {
  const res = await fetch(`${BASE_URL}/api/query/stream`, {
    method: 'POST',
    headers: authHeaders(),
    body: JSON.stringify({ question, top_k: topK, role, session_id: sessionId, conversation_id: conversationId, model, search_mode: searchMode }),
  })
  if (!res.ok) throw new Error(`Stream failed: ${res.statusText}`)

  const reader = res.body!.getReader()
  const decoder = new TextDecoder()
  let buffer = ''

  while (true) {
    const { done, value } = await reader.read()
    if (done) break
    buffer += decoder.decode(value, { stream: true })
    const lines = buffer.split('\n')
    buffer = lines.pop() ?? ''
    for (const line of lines) {
      if (line.startsWith('data: ')) {
        try {
          yield JSON.parse(line.slice(6))
        } catch {}
      }
    }
  }
}

export interface AvailableModels {
  models: string[]
  default: string | null
}

export async function fetchAvailableModels(): Promise<AvailableModels> {
  const res = await fetch(`${BASE_URL}/api/models/`)
  if (!res.ok) throw new Error('Failed to fetch models')
  return res.json()
}

export async function fetchDocuments(params?: {
  doc_type?: string
  sensitivity_level?: string
}): Promise<Document[]> {
  const qs = new URLSearchParams()
  if (params?.doc_type) qs.set('doc_type', params.doc_type)
  if (params?.sensitivity_level) qs.set('sensitivity_level', params.sensitivity_level)
  const res = await fetch(`${BASE_URL}/api/documents/${qs.toString() ? '?' + qs : ''}`, { headers: authHeaders() })
  if (!res.ok) throw new Error('Failed to fetch documents')
  return res.json()
}

export async function fetchDocumentDuplicates(docId: string): Promise<DuplicateMatch[]> {
  const res = await fetch(`${BASE_URL}/api/documents/${docId}/duplicates`)
  if (!res.ok) throw new Error('Failed to fetch duplicates')
  return res.json()
}

export async function translateText(text: string, targetLanguage: 'arabic' | 'english'): Promise<string> {
  const res = await fetch(`${BASE_URL}/api/documents/translate`, {
    method: 'POST',
    headers: authHeaders(),
    body: JSON.stringify({ text, target_language: targetLanguage }),
  })
  if (!res.ok) throw new Error('Translation failed')
  const data = await res.json()
  return data.translated_text
}

export async function fetchRetentionPolicies(): Promise<RetentionPolicy[]> {
  const res = await fetch(`${BASE_URL}/api/compliance/retention/policies`)
  if (!res.ok) throw new Error('Failed to fetch retention policies')
  return res.json()
}

export async function fetchDocumentRetention(docId: string): Promise<DocumentRetention | null> {
  const res = await fetch(`${BASE_URL}/api/compliance/retention/documents/${docId}`)
  if (res.status === 404) return null
  if (!res.ok) throw new Error('Failed to fetch retention')
  return res.json()
}

export async function fetchExpiringDocuments(withinDays: number): Promise<DocumentRetention[]> {
  const res = await fetch(`${BASE_URL}/api/compliance/retention/documents?expiring_within_days=${withinDays}`)
  if (!res.ok) throw new Error('Failed to fetch expiring documents')
  return res.json()
}

export async function fetchEvaluationMeetings(limit = 250): Promise<EvaluationMeeting[]> {
  const res = await fetch(`${BASE_URL}/api/meetings/evaluation-samples?limit=${limit}`, { headers: authHeaders() })
  if (!res.ok) throw new Error('Failed to fetch Meeting Intelligence evaluation samples')
  const data = await res.json()
  return data.meetings ?? []
}

export async function fetchClassificationModels(): Promise<ClassificationModelInfo[]> {
  const res = await fetch(`${BASE_URL}/api/evals/classification/models`)
  if (!res.ok) throw new Error('Failed to fetch classification models')
  const data = await res.json()
  return data.models ?? []
}

export async function fetchClassificationRuns(limit = 25): Promise<ClassificationRunSummary[]> {
  const res = await fetch(`${BASE_URL}/api/evals/classification/runs?limit=${limit}`)
  if (!res.ok) throw new Error('Failed to fetch classification runs')
  const data = await res.json()
  return data.runs ?? []
}

export async function fetchClassificationModelMetrics(modelName: string, runId?: string): Promise<ClassificationModelMetrics> {
  const qs = new URLSearchParams({ model_name: modelName })
  if (runId) qs.set('run_id', runId)
  const res = await fetch(`${BASE_URL}/api/evals/classification/model-metrics?${qs}`)
  if (!res.ok) throw new Error('Failed to fetch classification model metrics')
  return res.json()
}

export async function fetchMeetingIntelligenceRuns(limit = 25): Promise<MeetingIntelligenceRunSummary[]> {
  const res = await fetch(`${BASE_URL}/api/metrics/meeting-intelligence/runs?limit=${limit}`)
  if (!res.ok) throw new Error('Failed to fetch Meeting Intelligence runs')
  const data = await res.json()
  return data.runs ?? []
}

export async function fetchMeetingIntelligenceRun(runId: string): Promise<MeetingIntelligenceRunSummary | null> {
  const res = await fetch(`${BASE_URL}/api/metrics/meeting-intelligence/runs/${runId}`)
  if (!res.ok) throw new Error('Failed to fetch Meeting Intelligence run')
  const data = await res.json()
  return data.summary ?? null
}

export async function fetchMeetingIntelligenceBreakdowns(runId: string): Promise<MeetingIntelligenceBreakdownsResponse> {
  const res = await fetch(`${BASE_URL}/api/metrics/meeting-intelligence/runs/${runId}/breakdowns`)
  if (!res.ok) throw new Error('Failed to fetch Meeting Intelligence breakdowns')
  return res.json()
}

export async function fetchMeetingIntelligenceExamples(runId: string, limit = 25): Promise<MeetingIntelligenceExample[]> {
  const res = await fetch(`${BASE_URL}/api/metrics/meeting-intelligence/runs/${runId}/examples?limit=${limit}`)
  if (!res.ok) throw new Error('Failed to fetch Meeting Intelligence examples')
  const data = await res.json()
  return data.examples ?? []
}

export async function fetchLlmEsgSummary(params?: MetricsQueryParams): Promise<LlmEsgSummary | null> {
  const res = await fetch(`${BASE_URL}/api/metrics/llm-esg/summary${metricsQuery(params)}`)
  if (!res.ok) throw new Error('Failed to fetch LLM ESG summary')
  const data = await res.json()
  return data.summary ?? null
}

export async function fetchLlmEsgBreakdowns(params?: MetricsQueryParams): Promise<LlmEsgBreakdown[]> {
  const res = await fetch(`${BASE_URL}/api/metrics/llm-esg/breakdowns${metricsQuery(params)}`)
  if (!res.ok) throw new Error('Failed to fetch LLM ESG breakdowns')
  const data = await res.json()
  return data.breakdowns ?? []
}

export async function fetchLlmEsgRuns(params?: MetricsQueryParams): Promise<LlmEsgRunUsage[]> {
  const res = await fetch(`${BASE_URL}/api/metrics/llm-esg/runs${metricsQuery(params)}`)
  if (!res.ok) throw new Error('Failed to fetch LLM ESG runs')
  const data = await res.json()
  return data.runs ?? []
}

export async function fetchLlmEsgDocuments(params?: MetricsQueryParams): Promise<LlmEsgDocumentUsage[]> {
  const res = await fetch(`${BASE_URL}/api/metrics/llm-esg/documents${metricsQuery(params)}`)
  if (!res.ok) throw new Error('Failed to fetch LLM ESG documents')
  const data = await res.json()
  return data.documents ?? []
}

export async function fetchPromptfooRuns(limit = 50): Promise<PromptfooRunSummary[]> {
  const res = await fetch(`${BASE_URL}/api/metrics/promptfoo/runs?limit=${limit}`)
  if (!res.ok) throw new Error('Failed to fetch Promptfoo runs')
  const data = await res.json()
  return data.runs ?? []
}

export async function fetchPromptfooRun(runId: string): Promise<PromptfooRunSummary | null> {
  const res = await fetch(`${BASE_URL}/api/metrics/promptfoo/runs/${runId}`)
  if (!res.ok) throw new Error('Failed to fetch Promptfoo run')
  const data = await res.json()
  return data.summary ?? null
}

export async function fetchPromptfooBreakdowns(runId: string): Promise<PromptfooBreakdownsResponse> {
  const res = await fetch(`${BASE_URL}/api/metrics/promptfoo/runs/${runId}/breakdowns`)
  if (!res.ok) throw new Error('Failed to fetch Promptfoo breakdowns')
  return res.json()
}

export async function fetchPromptfooFailures(runId: string, limit = 100): Promise<PromptfooFailureRow[]> {
  const res = await fetch(`${BASE_URL}/api/metrics/promptfoo/runs/${runId}/failures?limit=${limit}`)
  if (!res.ok) throw new Error('Failed to fetch Promptfoo failures')
  const data = await res.json()
  return data.failures ?? []
}

export async function fetchChunkingRuns(limit = 25): Promise<ChunkingRunSummary[]> {
  const res = await fetch(`${BASE_URL}/api/metrics/chunking/runs?limit=${limit}`)
  if (!res.ok) throw new Error('Failed to fetch chunking evaluation runs')
  const data = await res.json()
  return data.runs ?? []
}

export async function fetchChunkingRun(runId: string): Promise<ChunkingRunSummary | null> {
  const res = await fetch(`${BASE_URL}/api/metrics/chunking/runs/${runId}`)
  if (!res.ok) throw new Error('Failed to fetch chunking evaluation run')
  const data = await res.json()
  return data.summary ?? null
}

export async function fetchChunkingStrategies(runId: string): Promise<ChunkingStrategySummary[]> {
  const res = await fetch(`${BASE_URL}/api/metrics/chunking/runs/${runId}/strategies`)
  if (!res.ok) throw new Error('Failed to fetch chunking strategy summaries')
  const data = await res.json()
  return data.strategies ?? []
}

export async function fetchChunkingMetrics(runId: string): Promise<ChunkingMetricComparisonRow[]> {
  const res = await fetch(`${BASE_URL}/api/metrics/chunking/runs/${runId}/metrics`)
  if (!res.ok) throw new Error('Failed to fetch chunking metric comparison')
  const data = await res.json()
  return data.metrics ?? []
}

export async function fetchChunkingDocuments(runId: string, limit = 100): Promise<ChunkingDocumentResult[]> {
  const res = await fetch(`${BASE_URL}/api/metrics/chunking/runs/${runId}/documents?limit=${limit}`)
  if (!res.ok) throw new Error('Failed to fetch chunking document results')
  const data = await res.json()
  return data.documents ?? []
}

// ── RAG eval (promptfoo) ─────────────────────────────────────────────

export interface RagEvalSummary {
  eval_id: string | null
  timestamp: string | null
  test_pass_count: number
  test_fail_count: number
  test_error_count: number
  assert_pass_count: number
  assert_fail_count: number
  total_latency_ms: number
}

export interface RagEvalTest {
  test_idx: number
  description: string | null
  question: string | null
  ground_truth: string | null
  answer: string | null
  sources: string[]
  pass: boolean
  score: number | null
  reason: string | null
  latency_ms: number | null
  failure_reason: string | null
}

export interface RagEvalResult {
  status: 'passed' | 'failed' | 'timeout' | 'error'
  summary: RagEvalSummary | null
  tests: RagEvalTest[]
  error?: string
}

export interface RagEvalTriggerResponse {
  task_id: string
  status: string
  message: string
}

export type RagEvalTestStatus = 'pending' | 'running' | 'passed' | 'failed' | 'errored'

export interface RagEvalTestProgress {
  idx: number
  description: string
  status: RagEvalTestStatus
  latency_ms: number | null
}

export interface RagEvalProgress {
  phase: string
  current: number
  total: number
  pass_count: number
  fail_count: number
  error_count: number
  log_tail: string[]
  tests_progress?: RagEvalTestProgress[]
}

export interface RagAvailableTest {
  idx: number
  description: string
  question: string | null
  judged: boolean
}

export interface RagEvalStatusResponse {
  task_id: string
  status: string  // PENDING | STARTED | PROGRESS | SUCCESS | FAILURE | RETRY | REVOKED
  result: RagEvalResult | RagEvalProgress | null
}

export async function triggerRagEval(testIndices?: number[]): Promise<RagEvalTriggerResponse> {
  const res = await fetch(`${BASE_URL}/api/evals/run`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ test_indices: testIndices && testIndices.length ? testIndices : null }),
  })
  if (!res.ok) throw new Error(`Failed to start eval: ${res.statusText}`)
  return res.json()
}

export async function fetchRagEvalStatus(taskId: string): Promise<RagEvalStatusResponse> {
  const res = await fetch(`${BASE_URL}/api/evals/status/${taskId}`)
  if (!res.ok) throw new Error(`Failed to fetch eval status: ${res.statusText}`)
  return res.json()
}

export async function cancelRagEval(taskId: string): Promise<RagEvalTriggerResponse> {
  const res = await fetch(`${BASE_URL}/api/evals/cancel/${taskId}`, { method: 'POST' })
  if (!res.ok) throw new Error(`Failed to cancel eval: ${res.statusText}`)
  return res.json()
}

export async function fetchAvailableEvalTests(): Promise<RagAvailableTest[]> {
  const res = await fetch(`${BASE_URL}/api/evals/tests`)
  if (!res.ok) throw new Error(`Failed to fetch eval tests: ${res.statusText}`)
  const data = await res.json()
  return data.tests ?? []
}
