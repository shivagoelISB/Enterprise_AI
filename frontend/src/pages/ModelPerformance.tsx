import { useEffect, useMemo, useState, type ReactNode } from 'react'
import { useTranslation } from 'react-i18next'
import {
  ClassificationModelInfo,
  ClassificationModelMetrics,
  ClassificationRunSummary,
  ChunkingDocumentResult,
  ChunkingMetricComparisonRow,
  ChunkingRunSummary,
  ChunkingStrategySummary,
  LlmEsgBreakdown,
  LlmEsgDocumentUsage,
  LlmEsgRunUsage,
  LlmEsgSummary,
  MeetingIntelligenceBreakdown,
  MeetingIntelligenceBreakdownsResponse,
  MeetingIntelligenceExample,
  MeetingIntelligenceRunSummary,
  PromptfooBreakdownRow,
  PromptfooBreakdownsResponse,
  PromptfooFailureRow,
  PromptfooRunSummary,
} from '../types'
import {
  fetchClassificationModelMetrics,
  fetchClassificationModels,
  fetchClassificationRuns,
  fetchChunkingDocuments,
  fetchChunkingMetrics,
  fetchChunkingRun,
  fetchChunkingRuns,
  fetchChunkingStrategies,
  fetchLlmEsgBreakdowns,
  fetchLlmEsgDocuments,
  fetchLlmEsgRuns,
  fetchLlmEsgSummary,
  fetchMeetingIntelligenceBreakdowns,
  fetchMeetingIntelligenceExamples,
  fetchMeetingIntelligenceRun,
  fetchMeetingIntelligenceRuns,
  fetchPromptfooBreakdowns,
  fetchPromptfooFailures,
  fetchPromptfooRun,
  fetchPromptfooRuns,
} from '../api/client'

type ComparisonRow = {
  id: string
  label: string
  higher: boolean
  format: (value: number | null) => string
  value: (metrics: ClassificationModelMetrics) => number | null
}

const COMPARISON_ROWS: ComparisonRow[] = [
  { id: 'accuracy', label: 'Accuracy', higher: true, format: formatPercent, value: metrics => metrics.accuracy },
  { id: 'precision', label: 'Precision', higher: true, format: formatPercent, value: metrics => metrics.precision },
  { id: 'recall', label: 'Recall', higher: true, format: formatPercent, value: metrics => metrics.recall },
  { id: 'f1', label: 'F1', higher: true, format: formatPercent, value: metrics => metrics.f1 },
  { id: 'entity_precision', label: 'NER precision', higher: true, format: formatPercent, value: metrics => metrics.entity_recognition?.precision ?? null },
  { id: 'entity_recall', label: 'NER recall', higher: true, format: formatPercent, value: metrics => metrics.entity_recognition?.recall ?? null },
  { id: 'entity_f1', label: 'NER F1', higher: true, format: formatPercent, value: metrics => metrics.entity_recognition?.f1 ?? null },
  { id: 'keyword_precision_at_k', label: 'Keyword precision@k', higher: true, format: formatPercent, value: metrics => metrics.keyword_extraction?.precision_at_k ?? null },
  { id: 'keyword_recall_at_k', label: 'Keyword recall@k', higher: true, format: formatPercent, value: metrics => metrics.keyword_extraction?.recall_at_k ?? null },
  { id: 'keyword_f1_at_k', label: 'Keyword F1@k', higher: true, format: formatPercent, value: metrics => metrics.keyword_extraction?.f1_at_k ?? null },
  { id: 'keyword_jaccard', label: 'Keyword Jaccard', higher: true, format: formatPercent, value: metrics => metrics.keyword_extraction?.jaccard ?? null },
  { id: 'summary_overall', label: 'Summary overall', higher: true, format: formatPercent, value: metrics => metrics.summarization?.overall_score ?? null },
  { id: 'summary_coverage', label: 'Summary coverage', higher: true, format: formatPercent, value: metrics => metrics.summarization?.coverage_score ?? null },
  { id: 'summary_no_hallucination', label: 'Summary no hallucination', higher: true, format: formatPercent, value: metrics => metrics.summarization?.no_hallucination_score ?? null },
  { id: 'summary_sensitivity', label: 'Summary sensitivity', higher: true, format: formatPercent, value: metrics => metrics.summarization?.sensitivity_compliance_score ?? null },
  { id: 'summary_clarity', label: 'Summary clarity', higher: true, format: formatPercent, value: metrics => metrics.summarization?.clarity_conciseness_score ?? null },
  { id: 'summary_obligations', label: 'Summary obligations', higher: true, format: formatPercent, value: metrics => metrics.summarization?.obligations_score ?? null },
  { id: 'latency_p50_ms', label: 'Latency p50', higher: false, format: formatMs, value: metrics => metrics.latency_p50_ms },
  { id: 'latency_p95_ms', label: 'Latency p95', higher: false, format: formatMs, value: metrics => metrics.latency_p95_ms },
  { id: 'invalid_json_rate', label: 'Invalid JSON', higher: false, format: formatPercent, value: metrics => metrics.invalid_json_rate },
  { id: 'error_rate', label: 'Error rate', higher: false, format: formatPercent, value: metrics => metrics.error_rate },
]
type PerformanceTab = 'search' | 'elibrary' | 'meeting' | 'metrics'
type MetricsTab = 'esg' | 'promptfoo' | 'chunking'

export default function ModelPerformance() {
  const { t } = useTranslation()
  const [activeTab, setActiveTab] = useState<PerformanceTab>('elibrary')
  const [activeMetricsTab, setActiveMetricsTab] = useState<MetricsTab>('esg')
  const [models, setModels] = useState<ClassificationModelInfo[]>([])
  const [selectedModel, setSelectedModel] = useState('')
  const [classificationRuns, setClassificationRuns] = useState<ClassificationRunSummary[]>([])
  const [selectedClassificationRunId, setSelectedClassificationRunId] = useState('')
  const [selectedForCompare, setSelectedForCompare] = useState<string[]>([])
  const [metricsByModel, setMetricsByModel] = useState<Record<string, ClassificationModelMetrics>>({})
  const [metricsByRun, setMetricsByRun] = useState<Record<string, ClassificationModelMetrics>>({})
  const [comparisonModels, setComparisonModels] = useState<string[]>([])
  const [loading, setLoading] = useState(true)
  const [error, setError] = useState('')
  const [meetingRuns, setMeetingRuns] = useState<MeetingIntelligenceRunSummary[]>([])
  const [selectedMeetingRunId, setSelectedMeetingRunId] = useState('')
  const [meetingSummary, setMeetingSummary] = useState<MeetingIntelligenceRunSummary | null>(null)
  const [meetingBreakdowns, setMeetingBreakdowns] = useState<MeetingIntelligenceBreakdownsResponse | null>(null)
  const [meetingExamples, setMeetingExamples] = useState<MeetingIntelligenceExample[]>([])
  const [meetingLoading, setMeetingLoading] = useState(true)
  const [meetingError, setMeetingError] = useState('')
  const [esgSummary, setEsgSummary] = useState<LlmEsgSummary | null>(null)
  const [esgBreakdowns, setEsgBreakdowns] = useState<LlmEsgBreakdown[]>([])
  const [esgRuns, setEsgRuns] = useState<LlmEsgRunUsage[]>([])
  const [esgDocuments, setEsgDocuments] = useState<LlmEsgDocumentUsage[]>([])
  const [esgLoading, setEsgLoading] = useState(false)
  const [esgError, setEsgError] = useState('')
  const [esgFilters, setEsgFilters] = useState({
    taskType: 'all',
    modelName: 'all',
    provider: 'all',
    timeWindow: 'all',
  })
  const [promptfooRuns, setPromptfooRuns] = useState<PromptfooRunSummary[]>([])
  const [selectedPromptfooRunId, setSelectedPromptfooRunId] = useState('')
  const [promptfooSummary, setPromptfooSummary] = useState<PromptfooRunSummary | null>(null)
  const [promptfooBreakdowns, setPromptfooBreakdowns] = useState<PromptfooBreakdownsResponse | null>(null)
  const [promptfooFailures, setPromptfooFailures] = useState<PromptfooFailureRow[]>([])
  const [promptfooLoading, setPromptfooLoading] = useState(false)
  const [promptfooError, setPromptfooError] = useState('')
  const [chunkingRuns, setChunkingRuns] = useState<ChunkingRunSummary[]>([])
  const [selectedChunkingRunId, setSelectedChunkingRunId] = useState('')
  const [chunkingSummary, setChunkingSummary] = useState<ChunkingRunSummary | null>(null)
  const [chunkingStrategies, setChunkingStrategies] = useState<ChunkingStrategySummary[]>([])
  const [chunkingMetrics, setChunkingMetrics] = useState<ChunkingMetricComparisonRow[]>([])
  const [chunkingDocuments, setChunkingDocuments] = useState<ChunkingDocumentResult[]>([])
  const [chunkingLoading, setChunkingLoading] = useState(false)
  const [chunkingError, setChunkingError] = useState('')

  useEffect(() => {
    setLoading(true)
    Promise.all([fetchClassificationModels(), fetchClassificationRuns()])
      .then(([modelItems, runItems]) => {
        setModels(modelItems)
        setClassificationRuns(runItems)
        const firstRun = runItems[0]
        const firstModel = firstRun?.model_name ?? modelItems[0]?.model_name ?? ''
        setSelectedModel(firstModel)
        setSelectedClassificationRunId(firstRun?.run_id ?? '')
        setSelectedForCompare(firstModel ? [firstModel] : [])
      })
      .catch(err => setError(err.message))
      .finally(() => setLoading(false))
  }, [])

  useEffect(() => {
    setMeetingLoading(true)
    fetchMeetingIntelligenceRuns()
      .then(items => {
        setMeetingRuns(items)
        setSelectedMeetingRunId(items[0]?.eval_run_id ?? '')
      })
      .catch(err => setMeetingError(err.message))
      .finally(() => setMeetingLoading(false))
  }, [])

  useEffect(() => {
    if (!selectedMeetingRunId) {
      setMeetingSummary(null)
      setMeetingBreakdowns(null)
      setMeetingExamples([])
      return
    }
    setMeetingError('')
    Promise.all([
      fetchMeetingIntelligenceRun(selectedMeetingRunId),
      fetchMeetingIntelligenceBreakdowns(selectedMeetingRunId),
      fetchMeetingIntelligenceExamples(selectedMeetingRunId),
    ])
      .then(([summary, breakdowns, examples]) => {
        setMeetingSummary(summary)
        setMeetingBreakdowns(breakdowns)
        setMeetingExamples(examples)
      })
      .catch(err => setMeetingError(err.message))
  }, [selectedMeetingRunId])

  useEffect(() => {
    const run = classificationRuns.find(item => item.run_id === selectedClassificationRunId)
    if (!run) return
    setSelectedModel(run.model_name)
    if (metricsByRun[run.run_id]) return
    fetchClassificationModelMetrics(run.model_name, run.run_id)
      .then(data => setMetricsByRun(prev => ({ ...prev, [run.run_id]: data })))
      .catch(err => setError(err.message))
  }, [selectedClassificationRunId, classificationRuns, metricsByRun])

  useEffect(() => {
    if (!selectedModel || metricsByModel[selectedModel]) return
    fetchClassificationModelMetrics(selectedModel)
      .then(data => setMetricsByModel(prev => ({ ...prev, [selectedModel]: data })))
      .catch(err => setError(err.message))
  }, [selectedModel, metricsByModel])

  useEffect(() => {
    if (activeTab !== 'metrics' || activeMetricsTab !== 'esg') return
    setEsgLoading(true)
    setEsgError('')
    const params = {
      taskType: esgFilters.taskType,
      modelName: esgFilters.modelName,
      provider: esgFilters.provider,
      timeWindow: esgFilters.timeWindow,
      limit: 100,
    }
    Promise.all([
      fetchLlmEsgSummary(params),
      fetchLlmEsgBreakdowns(params),
      fetchLlmEsgRuns(params),
      fetchLlmEsgDocuments(params),
    ])
      .then(([summary, breakdowns, runs, documents]) => {
        setEsgSummary(summary)
        setEsgBreakdowns(breakdowns)
        setEsgRuns(runs)
        setEsgDocuments(documents)
      })
      .catch(err => setEsgError(err.message))
      .finally(() => setEsgLoading(false))
  }, [activeTab, activeMetricsTab, esgFilters])

  useEffect(() => {
    if (activeTab !== 'search' && (activeTab !== 'metrics' || activeMetricsTab !== 'promptfoo')) return
    setPromptfooLoading(true)
    setPromptfooError('')
    fetchPromptfooRuns()
      .then(items => {
        setPromptfooRuns(items)
        setSelectedPromptfooRunId(current => current || items[0]?.run_id || '')
      })
      .catch(err => setPromptfooError(err.message))
      .finally(() => setPromptfooLoading(false))
  }, [activeTab, activeMetricsTab])

  useEffect(() => {
    if (activeTab !== 'search' && (activeTab !== 'metrics' || activeMetricsTab !== 'promptfoo')) return
    if (!selectedPromptfooRunId) {
      setPromptfooSummary(null)
      setPromptfooBreakdowns(null)
      setPromptfooFailures([])
      return
    }
    setPromptfooLoading(true)
    setPromptfooError('')
    Promise.all([
      fetchPromptfooRun(selectedPromptfooRunId),
      fetchPromptfooBreakdowns(selectedPromptfooRunId),
      fetchPromptfooFailures(selectedPromptfooRunId),
    ])
      .then(([summary, breakdowns, failures]) => {
        setPromptfooSummary(summary)
        setPromptfooBreakdowns(breakdowns)
        setPromptfooFailures(failures)
      })
      .catch(err => setPromptfooError(err.message))
      .finally(() => setPromptfooLoading(false))
  }, [activeTab, activeMetricsTab, selectedPromptfooRunId])

  useEffect(() => {
    if (activeTab !== 'metrics' || activeMetricsTab !== 'chunking') return
    setChunkingLoading(true)
    setChunkingError('')
    fetchChunkingRuns()
      .then(items => {
        setChunkingRuns(items)
        setSelectedChunkingRunId(current => current || items[0]?.comparison_run_id || '')
      })
      .catch(err => setChunkingError(err.message))
      .finally(() => setChunkingLoading(false))
  }, [activeTab, activeMetricsTab])

  useEffect(() => {
    if (activeTab !== 'metrics' || activeMetricsTab !== 'chunking') return
    if (!selectedChunkingRunId) {
      setChunkingSummary(null)
      setChunkingStrategies([])
      setChunkingMetrics([])
      setChunkingDocuments([])
      return
    }
    setChunkingLoading(true)
    setChunkingError('')
    Promise.all([
      fetchChunkingRun(selectedChunkingRunId),
      fetchChunkingStrategies(selectedChunkingRunId),
      fetchChunkingMetrics(selectedChunkingRunId),
      fetchChunkingDocuments(selectedChunkingRunId),
    ])
      .then(([summary, strategies, metrics, documents]) => {
        setChunkingSummary(summary)
        setChunkingStrategies(strategies)
        setChunkingMetrics(metrics)
        setChunkingDocuments(documents)
      })
      .catch(err => setChunkingError(err.message))
      .finally(() => setChunkingLoading(false))
  }, [activeTab, activeMetricsTab, selectedChunkingRunId])

  const activeMetrics = selectedClassificationRunId ? metricsByRun[selectedClassificationRunId] : undefined

  const compare = async () => {
    setError('')
    const next = { ...metricsByModel }
    for (const model of selectedForCompare) {
      if (!next[model]) {
        next[model] = await fetchClassificationModelMetrics(model)
      }
    }
    setMetricsByModel(next)
    setComparisonModels(selectedForCompare)
  }

  const comparison = comparisonModels
    .map(model => metricsByModel[model])
    .filter(Boolean)

  return (
    <div className="flex-1 overflow-y-auto bg-slate-50">
      <div className="bg-white border-b border-slate-200 px-6 py-5">
        <h1 className="text-xl font-semibold text-slate-800">{t('performance.title')}</h1>
        <p className="text-sm text-slate-500 mt-0.5">{t('performance.subtitle')}</p>
      </div>

      <div className="p-6 space-y-6">
        <div className="inline-flex flex-wrap rounded-lg border border-slate-200 bg-white p-1 shadow-sm">
          <TabButton label={t('performance.aiSearch')} active={activeTab === 'search'} onClick={() => setActiveTab('search')} />
          <TabButton label={t('performance.aiELibrary')} active={activeTab === 'elibrary'} onClick={() => setActiveTab('elibrary')} />
          <TabButton label={t('performance.meetingIntelligence')} active={activeTab === 'meeting'} onClick={() => setActiveTab('meeting')} />
          <TabButton label={t('performance.metrics')} active={activeTab === 'metrics'} onClick={() => setActiveTab('metrics')} />
        </div>

        {activeTab === 'search' && (
          <PromptfooMetricsDashboard
            runs={promptfooRuns}
            selectedRunId={selectedPromptfooRunId}
            onSelectRun={setSelectedPromptfooRunId}
            summary={promptfooSummary}
            breakdowns={promptfooBreakdowns}
            failures={promptfooFailures}
            loading={promptfooLoading}
            error={promptfooError}
          />
        )}

        {activeTab === 'elibrary' && (
          <>
            {loading && <div className="h-64 flex items-center justify-center text-sm text-slate-400">{t('performance.loadingModelPerformance')}</div>}
            {error && <div className="rounded-lg border border-rose-200 bg-rose-50 px-4 py-3 text-sm text-rose-700">{error}</div>}
            {!loading && models.length === 0 && (
              <div className="rounded-lg border border-slate-200 bg-white p-6 text-sm text-slate-500">
                {t('performance.noClassification')}
              </div>
            )}

            {models.length > 0 && (
              <>
                <ClassificationRunControlCard
                  runs={classificationRuns}
                  selectedRunId={selectedClassificationRunId}
                  onSelectRun={setSelectedClassificationRunId}
                  metrics={activeMetrics}
                />

                {activeMetrics && (
                  <ELibraryMetricSections metrics={activeMetrics} />
                )}

                <ComparisonCard
                  models={models}
                  selected={selectedForCompare}
                  onToggle={model => {
                    setSelectedForCompare(prev =>
                      prev.includes(model)
                        ? prev.filter(item => item !== model)
                        : [...prev, model],
                    )
                  }}
                  onCompare={compare}
                  comparison={comparison}
                />
              </>
            )}
          </>
        )}

        {activeTab === 'meeting' && (
          <MeetingIntelligenceDashboard
            runs={meetingRuns}
            selectedRunId={selectedMeetingRunId}
            onSelectRun={setSelectedMeetingRunId}
            summary={meetingSummary}
            breakdowns={meetingBreakdowns}
            examples={meetingExamples}
            loading={meetingLoading}
            error={meetingError}
          />
        )}

        {activeTab === 'metrics' && (
          <div className="space-y-6">
            <div className="inline-flex flex-wrap rounded-lg border border-slate-200 bg-white p-1 shadow-sm">
              <TabButton label={t('performance.esgMetrics')} active={activeMetricsTab === 'esg'} onClick={() => setActiveMetricsTab('esg')} />
              <TabButton label={t('performance.promptfooMetrics')} active={activeMetricsTab === 'promptfoo'} onClick={() => setActiveMetricsTab('promptfoo')} />
              <TabButton label={t('performance.chunkingMetrics')} active={activeMetricsTab === 'chunking'} onClick={() => setActiveMetricsTab('chunking')} />
            </div>

            {activeMetricsTab === 'esg' && (
              <EsgMetricsDashboard
                summary={esgSummary}
                breakdowns={esgBreakdowns}
                runs={esgRuns}
                documents={esgDocuments}
                loading={esgLoading}
                error={esgError}
                filters={esgFilters}
                onFiltersChange={setEsgFilters}
              />
            )}

            {activeMetricsTab === 'promptfoo' && (
              <PromptfooMetricsDashboard
                runs={promptfooRuns}
                selectedRunId={selectedPromptfooRunId}
                onSelectRun={setSelectedPromptfooRunId}
                summary={promptfooSummary}
                breakdowns={promptfooBreakdowns}
                failures={promptfooFailures}
                loading={promptfooLoading}
                error={promptfooError}
              />
            )}

            {activeMetricsTab === 'chunking' && (
              <ChunkingMetricsDashboard
                runs={chunkingRuns}
                selectedRunId={selectedChunkingRunId}
                onSelectRun={setSelectedChunkingRunId}
                summary={chunkingSummary}
                strategies={chunkingStrategies}
                metrics={chunkingMetrics}
                documents={chunkingDocuments}
                loading={chunkingLoading}
                error={chunkingError}
              />
            )}
          </div>
        )}
      </div>
    </div>
  )
}

function TabButton({
  label,
  active,
  onClick,
}: {
  label: string
  active: boolean
  onClick: () => void
}) {
  return (
    <button
      onClick={onClick}
      className={`px-4 py-2 rounded-md text-sm font-medium transition-colors ${
        active ? 'bg-slate-900 text-white' : 'text-slate-500 hover:text-slate-800'
      }`}
    >
      {label}
    </button>
  )
}

function MeetingIntelligenceDashboard({
  runs,
  selectedRunId,
  onSelectRun,
  summary,
  breakdowns,
  examples,
  loading,
  error,
}: {
  runs: MeetingIntelligenceRunSummary[]
  selectedRunId: string
  onSelectRun: (runId: string) => void
  summary: MeetingIntelligenceRunSummary | null
  breakdowns: MeetingIntelligenceBreakdownsResponse | null
  examples: MeetingIntelligenceExample[]
  loading: boolean
  error: string
}) {
  const { t } = useTranslation()
  if (loading) {
    return <div className="h-64 flex items-center justify-center text-sm text-slate-400">{t('performance.loadingMeetingMetrics')}</div>
  }

  if (error) {
    return <div className="rounded-lg border border-rose-200 bg-rose-50 px-4 py-3 text-sm text-rose-700">{error}</div>
  }

  if (runs.length === 0) {
    return (
      <div className="rounded-lg border border-slate-200 bg-white p-6 text-sm text-slate-500">
        {t('performance.noMeetingResults')}
      </div>
    )
  }

  return (
    <div className="space-y-6">
      <MeetingRunControlCard
        runs={runs}
        selectedRunId={selectedRunId}
        onSelectRun={onSelectRun}
        summary={summary}
      />

      {summary ? (
        <>
          <MeetingMetricCards summary={summary} />
          <MeetingBreakdownTables breakdowns={breakdowns} />
          <MeetingModelComparison runs={runs} />
          <FailureExamples examples={examples} />
        </>
      ) : (
        <div className="rounded-lg border border-slate-200 bg-white p-6 text-sm text-slate-500">
          {t('performance.selectMeetingRun')}
        </div>
      )}
    </div>
  )
}

function FilterSelect({
  label,
  value,
  onChange,
  options,
}: {
  label: string
  value: string
  onChange: (value: string) => void
  options: { value: string; label: string }[]
}) {
  return (
    <label className="block">
      <span className="text-xs font-medium text-slate-500">{label}</span>
      <select
        value={value}
        onChange={event => onChange(event.target.value)}
        className="mt-1 w-full rounded-lg border border-slate-200 bg-white px-3 py-2 text-sm text-slate-700"
      >
        {options.map(option => (
          <option key={option.value} value={option.value}>{option.label}</option>
        ))}
      </select>
    </label>
  )
}

function EsgMetricsDashboard({
  summary,
  breakdowns,
  runs,
  documents,
  loading,
  error,
  filters,
  onFiltersChange,
}: {
  summary: LlmEsgSummary | null
  breakdowns: LlmEsgBreakdown[]
  runs: LlmEsgRunUsage[]
  documents: LlmEsgDocumentUsage[]
  loading: boolean
  error: string
  filters: { taskType: string; modelName: string; provider: string; timeWindow: string }
  onFiltersChange: (filters: { taskType: string; modelName: string; provider: string; timeWindow: string }) => void
}) {
  const { t } = useTranslation()
  const taskOptions = unique(breakdowns.map(row => row.task_type))
  const modelOptions = unique(breakdowns.map(row => row.model_name))
  const providerOptions = unique(breakdowns.map(row => row.provider))
  const setFilter = (key: keyof typeof filters, value: string) => onFiltersChange({ ...filters, [key]: value })

  if (loading) {
    return <div className="h-64 flex items-center justify-center text-sm text-slate-400">{t('performance.loadingEsg')}</div>
  }

  if (error) {
    return <div className="rounded-lg border border-rose-200 bg-rose-50 px-4 py-3 text-sm text-rose-700">{error}</div>
  }

  if (!summary || summary.total_calls === 0) {
    return (
      <div className="rounded-lg border border-slate-200 bg-white p-6 text-sm text-slate-500">
        {t('performance.noLlmUsage')}
      </div>
    )
  }

  return (
    <div className="space-y-6">
      <section className="bg-white border border-slate-200 rounded-lg p-4 shadow-sm">
        <div className="grid grid-cols-1 md:grid-cols-4 gap-3">
          <FilterSelect label={t('common.task')} value={filters.taskType} onChange={value => setFilter('taskType', value)} options={[{ value: 'all', label: t('common.allTasks') }, ...taskOptions.map(value => ({ value, label: value }))]} />
          <FilterSelect label={t('common.model')} value={filters.modelName} onChange={value => setFilter('modelName', value)} options={[{ value: 'all', label: t('common.allModels') }, ...modelOptions.map(value => ({ value, label: value }))]} />
          <FilterSelect label={t('common.provider')} value={filters.provider} onChange={value => setFilter('provider', value)} options={[{ value: 'all', label: t('common.allProviders') }, ...providerOptions.map(value => ({ value, label: value }))]} />
          <FilterSelect
            label={t('common.timeWindow')}
            value={filters.timeWindow}
            onChange={value => setFilter('timeWindow', value)}
            options={[
              { value: 'all', label: t('common.allTime') },
              { value: '24h', label: t('common.last24h') },
              { value: '7d', label: t('common.last7d') },
              { value: '30d', label: t('common.last30d') },
            ]}
          />
        </div>
      </section>

      <EsgMetricCards summary={summary} />
      <EsgBreakdownTable rows={breakdowns} />
      <div className="grid grid-cols-1 xl:grid-cols-2 gap-4">
        <EsgRunTable rows={runs} />
        <EsgDocumentTable rows={documents} />
      </div>
    </div>
  )
}

function EsgMetricCards({ summary }: { summary: LlmEsgSummary }) {
  const { t } = useTranslation()
  const cards = [
    { label: 'LLM calls', value: formatTokens(summary.total_calls), detail: `${summary.successful_calls} successful · ${summary.failed_calls} failed`, tone: 'text-slate-800' },
    { label: t('common.tokens'), value: formatTokens(summary.total_tokens), detail: `${formatTokens(summary.total_input_tokens)} in · ${formatTokens(summary.total_output_tokens)} out`, tone: 'text-blue-600' },
    { label: t('common.energy'), value: formatWh(summary.total_estimated_energy_wh), detail: `${formatWh(summary.energy_wh_per_document)} per document`, tone: 'text-emerald-600' },
    { label: 'CO2e', value: formatCo2e(summary.total_estimated_co2e_g), detail: 'estimated from energy factor', tone: 'text-teal-600' },
    { label: 'Latency p50', value: formatMs(summary.p50_latency_ms), detail: `avg ${formatMs(summary.avg_latency_ms)}`, tone: 'text-amber-600' },
    { label: 'Latency p95', value: formatMs(summary.p95_latency_ms), detail: 'tail latency', tone: 'text-orange-600' },
    { label: 'Failure rate', value: formatPercent(summary.failure_rate), detail: `${summary.document_count} document keys`, tone: 'text-rose-600' },
    { label: 'Tokens / doc', value: formatTokens(summary.tokens_per_document), detail: 'normalized usage', tone: 'text-fuchsia-600' },
    { label: 'Observed range', value: formatDateTime(summary.last_seen_at), detail: `First ${formatDateTime(summary.first_seen_at)}`, tone: 'text-slate-700' },
  ]

  return (
    <section className="grid grid-cols-2 xl:grid-cols-4 gap-3">
      {cards.map(card => (
        <div key={card.label} className="bg-white border border-slate-200 rounded-lg p-4 shadow-sm min-h-28">
          <p className="text-xs text-slate-500">{card.label}</p>
          <p className={`text-2xl font-bold mt-2 ${card.tone}`}>{card.value}</p>
          <p className="text-xs text-slate-400 mt-1">{card.detail}</p>
        </div>
      ))}
    </section>
  )
}

function EsgBreakdownTable({ rows }: { rows: LlmEsgBreakdown[] }) {
  const { t } = useTranslation()
  return (
    <section className="bg-white border border-slate-200 rounded-lg shadow-sm overflow-hidden">
      <div className="px-4 py-3 border-b border-slate-100">
        <h2 className="text-sm font-semibold text-slate-700">{t('performance.usageByTask')}</h2>
      </div>
      <div className="overflow-x-auto">
        <table className="w-full text-xs">
          <thead>
            <tr className="text-start text-slate-500">
              <th className="p-3">{t('common.task')}</th>
              <th className="p-3">{t('common.model')}</th>
              <th className="p-3">{t('common.calls')}</th>
              <th className="p-3">{t('common.tokens')}</th>
              <th className="p-3">{t('common.energy')}</th>
              <th className="p-3">CO2e</th>
              <th className="p-3">{t('common.latency')}</th>
              <th className="p-3">{t('common.failures')}</th>
            </tr>
          </thead>
          <tbody>
            {rows.length === 0 && <tr><td colSpan={8} className="p-4 text-slate-400">{t('performance.noLlmUsage')}</td></tr>}
            {rows.map(row => (
              <tr key={`${row.task_type}-${row.provider}-${row.model_name}`} className="border-t border-slate-100">
                <td className="p-3 font-medium text-slate-700">{row.task_type}</td>
                <td className="p-3">{row.model_name}<span className="block text-slate-400">{row.provider}</span></td>
                <td className="p-3">{formatTokens(row.total_calls)}</td>
                <td className="p-3">{formatTokens(row.total_tokens)}</td>
                <td className="p-3">{formatWh(row.total_estimated_energy_wh)}</td>
                <td className="p-3">{formatCo2e(row.total_estimated_co2e_g)}</td>
                <td className="p-3">{formatMs(row.avg_latency_ms)}<span className="block text-slate-400">p95 {formatMs(row.p95_latency_ms)}</span></td>
                <td className="p-3">{formatPercent(row.failure_rate)}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </section>
  )
}

function EsgRunTable({ rows }: { rows: LlmEsgRunUsage[] }) {
  const { t } = useTranslation()
  return (
    <section className="bg-white border border-slate-200 rounded-lg shadow-sm overflow-hidden">
      <div className="px-4 py-3 border-b border-slate-100">
        <h2 className="text-sm font-semibold text-slate-700">{t('performance.runLevelUsage')}</h2>
      </div>
      <div className="overflow-x-auto">
        <table className="w-full text-xs">
          <thead>
            <tr className="text-start text-slate-500">
              <th className="p-3">{t('common.run')}</th>
              <th className="p-3">{t('common.task')}</th>
              <th className="p-3">{t('common.calls')}</th>
              <th className="p-3">{t('common.tokens')}</th>
              <th className="p-3">{t('common.energy')}</th>
              <th className="p-3">CO2e</th>
            </tr>
          </thead>
          <tbody>
            {rows.length === 0 && <tr><td colSpan={6} className="p-4 text-slate-400">{t('performance.noLlmUsage')}</td></tr>}
            {rows.slice(0, 12).map((row, index) => (
              <tr key={`${row.run_id}-${row.task_type}-${index}`} className="border-t border-slate-100">
                <td className="p-3 min-w-44">
                  <p className="font-mono text-slate-600 truncate max-w-44">{row.run_id ?? t('common.none')}</p>
                  <p className="text-slate-400 mt-1">{formatDateTime(row.last_seen_at)}</p>
                </td>
                <td className="p-3">{row.task_type}<span className="block text-slate-400">{row.model_name}</span></td>
                <td className="p-3">{formatTokens(row.total_calls)}</td>
                <td className="p-3">{formatTokens(row.total_tokens)}</td>
                <td className="p-3">{formatWh(row.total_estimated_energy_wh)}</td>
                <td className="p-3">{formatCo2e(row.total_estimated_co2e_g)}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </section>
  )
}

function EsgDocumentTable({ rows }: { rows: LlmEsgDocumentUsage[] }) {
  const { t } = useTranslation()
  return (
    <section className="bg-white border border-slate-200 rounded-lg shadow-sm overflow-hidden">
      <div className="px-4 py-3 border-b border-slate-100">
        <h2 className="text-sm font-semibold text-slate-700">{t('performance.highestCostDocuments')}</h2>
      </div>
      <div className="overflow-x-auto">
        <table className="w-full text-xs">
          <thead>
            <tr className="text-start text-slate-500">
              <th className="p-3">{t('common.documents')}</th>
              <th className="p-3">{t('common.task')}</th>
              <th className="p-3">{t('common.tokens')}</th>
              <th className="p-3">{t('common.latency')}</th>
              <th className="p-3">{t('common.energy')}</th>
              <th className="p-3">CO2e</th>
            </tr>
          </thead>
          <tbody>
            {rows.length === 0 && <tr><td colSpan={6} className="p-4 text-slate-400">{t('performance.noLlmUsage')}</td></tr>}
            {rows.slice(0, 12).map((row, index) => (
              <tr key={`${row.minio_key}-${row.task_type}-${index}`} className="border-t border-slate-100">
                <td className="p-3 min-w-52">
                  <p className="font-medium text-slate-700 truncate max-w-64">{row.minio_key ?? row.document_id ?? t('common.unknown')}</p>
                  <p className="text-slate-400 mt-1">{row.model_name}</p>
                </td>
                <td className="p-3">{row.task_type}</td>
                <td className="p-3">{formatTokens(row.total_tokens)}</td>
                <td className="p-3">{formatMs(row.total_latency_ms)}</td>
                <td className="p-3">{formatWh(row.estimated_energy_wh)}</td>
                <td className="p-3">{formatCo2e(row.estimated_co2e_g)}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </section>
  )
}

function ChunkingMetricsDashboard({
  runs,
  selectedRunId,
  onSelectRun,
  summary,
  strategies,
  metrics,
  documents,
  loading,
  error,
}: {
  runs: ChunkingRunSummary[]
  selectedRunId: string
  onSelectRun: (runId: string) => void
  summary: ChunkingRunSummary | null
  strategies: ChunkingStrategySummary[]
  metrics: ChunkingMetricComparisonRow[]
  documents: ChunkingDocumentResult[]
  loading: boolean
  error: string
}) {
  const { t } = useTranslation()
  if (loading) {
    return <div className="h-64 flex items-center justify-center text-sm text-slate-400">{t('performance.loadingChunking')}</div>
  }

  if (error) {
    return <div className="rounded-lg border border-rose-200 bg-rose-50 px-4 py-3 text-sm text-rose-700">{error}</div>
  }

  if (runs.length === 0) {
    return (
      <div className="rounded-lg border border-slate-200 bg-white p-6 text-sm text-slate-500">
        {t('performance.noChunkingRuns')}
      </div>
    )
  }

  return (
    <div className="space-y-6">
      <section className="bg-white border border-slate-200 rounded-lg p-4 shadow-sm">
        <div className="grid grid-cols-1 lg:grid-cols-[minmax(16rem,1.2fr)_2fr] gap-4">
          <FilterSelect
            label={t('performance.comparisonRun')}
            value={selectedRunId}
            onChange={onSelectRun}
            options={runs.map(run => ({ value: run.comparison_run_id, label: `${run.winning_strategy ?? 'pending'} · ${formatDateTime(run.started_at)}` }))}
          />
          <div>
            <p className="text-xs font-semibold text-slate-500 mb-2">{t('performance.runStatistics')}</p>
            <div className="grid grid-cols-2 xl:grid-cols-4 gap-3">
              <RunStat label={t('common.documents')} value={formatTokens(summary?.document_count ?? null)} detail={summary?.status ?? t('common.unknown')} />
              <RunStat label={t('common.winner')} value={summary?.winning_strategy ?? '—'} detail={`${t('common.score')} ${formatPercent(summary?.best_overall_score ?? null)}`} />
              <RunStat label="Strategies" value={formatTokens(summary?.strategy_count ?? null)} detail={`${formatTokens(summary?.total_chunks_generated ?? null)} ${t('common.chunks')}`} />
              <RunStat label={t('common.started')} value={formatDateTime(summary?.started_at ?? null)} detail={`${t('common.completed')} ${formatDateTime(summary?.completed_at ?? null)}`} />
            </div>
          </div>
        </div>
      </section>

      {summary ? (
        <>
          <ChunkingStrategyCards strategies={strategies} />
          <ChunkingScoreTable strategies={strategies} />
          <ChunkingMetricComparisonTable rows={metrics} />
          <ChunkingDocumentTable rows={documents} />
        </>
      ) : (
        <div className="rounded-lg border border-slate-200 bg-white p-6 text-sm text-slate-500">
          {t('performance.selectChunkingRun')}
        </div>
      )}
    </div>
  )
}

function ChunkingStrategyCards({ strategies }: { strategies: ChunkingStrategySummary[] }) {
  const ordered = [...strategies].sort((a, b) => b.overall_score - a.overall_score)

  return (
    <section className="grid grid-cols-1 xl:grid-cols-2 gap-4">
      {ordered.map(strategy => (
        <div key={strategy.strategy_name} className="bg-white border border-slate-200 rounded-lg p-4 shadow-sm">
          <div className="flex items-start justify-between gap-3">
            <div>
              <p className="text-xs text-slate-500">{strategy.chunker_name ?? 'Chunker'}</p>
              <h2 className="text-lg font-semibold text-slate-800 capitalize mt-1">{strategy.strategy_name}</h2>
            </div>
            <p className="text-2xl font-bold text-emerald-600">{formatPercent(strategy.overall_score)}</p>
          </div>
          <div className="grid grid-cols-2 md:grid-cols-4 gap-3 mt-4">
            <RunStat label="Structural" value={formatPercent(strategy.structural_score)} detail={`${formatPercent(strategy.metrics_json.pct_large_chunks ?? null)} large`} />
            <RunStat label="RAG" value={formatPercent(strategy.rag_score)} detail={`Trace ${formatPercent(strategy.metrics_json.citation_traceability_score ?? null)}`} />
            <RunStat label="Governance" value={formatPercent(strategy.governance_score)} detail={`Refs ${formatPercent(strategy.metrics_json.pct_chunks_with_page_or_time_ref ?? null)}`} />
            <RunStat label="Operational" value={formatPercent(strategy.operational_score)} detail={formatMs(strategy.avg_processing_time_ms_per_doc)} />
          </div>
        </div>
      ))}
    </section>
  )
}

function ChunkingScoreTable({ strategies }: { strategies: ChunkingStrategySummary[] }) {
  const { t } = useTranslation()
  return (
    <section className="bg-white border border-slate-200 rounded-lg shadow-sm overflow-hidden">
      <div className="px-4 py-3 border-b border-slate-100">
        <h2 className="text-sm font-semibold text-slate-700">{t('performance.strategyScorecard')}</h2>
      </div>
      <div className="overflow-x-auto">
        <table className="w-full text-xs">
          <thead>
            <tr className="text-start text-slate-500">
              <th className="p-3">{t('common.strategy')}</th>
              <th className="p-3">Overall</th>
              <th className="p-3">Structural</th>
              <th className="p-3">RAG</th>
              <th className="p-3">Governance</th>
              <th className="p-3">Operational</th>
              <th className="p-3">{t('common.chunks')}</th>
              <th className="p-3">Storage</th>
            </tr>
          </thead>
          <tbody>
            {strategies.length === 0 && <tr><td colSpan={8} className="p-4 text-slate-400">{t('performance.noChunkingRuns')}</td></tr>}
            {strategies.map(strategy => (
              <tr key={strategy.strategy_name} className="border-t border-slate-100">
                <td className="p-3 font-medium text-slate-700 capitalize">{strategy.strategy_name}<span className="block text-slate-400">{strategy.chunker_name ?? t('common.unknown')}</span></td>
                <td className="p-3 font-semibold text-emerald-700">{formatPercent(strategy.overall_score)}</td>
                <td className="p-3">{formatPercent(strategy.structural_score)}</td>
                <td className="p-3">{formatPercent(strategy.rag_score)}</td>
                <td className="p-3">{formatPercent(strategy.governance_score)}</td>
                <td className="p-3">{formatPercent(strategy.operational_score)}</td>
                <td className="p-3">{formatTokens(strategy.total_chunks)}<span className="block text-slate-400">{formatNumber(strategy.avg_tokens_per_chunk)} avg tokens</span></td>
                <td className="p-3">{formatTokens(strategy.storage_estimate_chars)} chars<span className="block text-slate-400">{formatTokens(strategy.estimated_embedding_calls)} embeds</span></td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </section>
  )
}

function ChunkingMetricComparisonTable({ rows }: { rows: ChunkingMetricComparisonRow[] }) {
  const { t } = useTranslation()
  const strategies = unique(rows.map(row => row.strategy_name))
  const metrics = Array.from(new Set(rows.map(row => `${row.metric_category}:${row.metric_name}`)))

  return (
    <section className="bg-white border border-slate-200 rounded-lg shadow-sm overflow-hidden">
      <div className="px-4 py-3 border-b border-slate-100">
        <h2 className="text-sm font-semibold text-slate-700">{t('performance.metricLevelComparison')}</h2>
      </div>
      <div className="overflow-x-auto">
        <table className="w-full text-xs">
          <thead>
            <tr className="text-start text-slate-500">
              <th className="p-3">{t('common.metric')}</th>
              <th className="p-3">{t('common.category')}</th>
              {strategies.map(strategy => <th key={strategy} className="p-3 capitalize">{strategy}</th>)}
              <th className="p-3">{t('common.winner')}</th>
            </tr>
          </thead>
          <tbody>
            {metrics.length === 0 && <tr><td colSpan={strategies.length + 3} className="p-4 text-slate-400">{t('performance.noChunkingRuns')}</td></tr>}
            {metrics.map(item => {
              const [category, metricName] = item.split(':')
              const values = strategies.map(strategy => rows.find(row => row.strategy_name === strategy && row.metric_name === metricName)?.metric_value ?? null)
              const higher = !chunkingLowerIsBetter(metricName)
              const best = bestValue(values, higher)
              const winner = best === null ? '—' : strategies[values.findIndex(value => value === best)] ?? '—'
              return (
                <tr key={item} className="border-t border-slate-100">
                  <td className="p-3 font-medium text-slate-700">{metricName}</td>
                  <td className="p-3 text-slate-500 capitalize">{category}</td>
                  {strategies.map((strategy, index) => {
                    const value = values[index]
                    const isBest = value !== null && best !== null && value === best
                    return (
                      <td key={strategy} className={`p-3 ${isBest ? 'bg-emerald-50 text-emerald-800 font-semibold' : 'text-slate-600'}`}>
                        {formatChunkingMetric(metricName, value)}
                      </td>
                    )
                  })}
                  <td className="p-3 capitalize text-slate-700">{winner}</td>
                </tr>
              )
            })}
          </tbody>
        </table>
      </div>
    </section>
  )
}

function ChunkingDocumentTable({ rows }: { rows: ChunkingDocumentResult[] }) {
  const { t } = useTranslation()
  return (
    <section className="bg-white border border-slate-200 rounded-lg shadow-sm overflow-hidden">
      <div className="px-4 py-3 border-b border-slate-100">
        <h2 className="text-sm font-semibold text-slate-700">Per-Document Output</h2>
      </div>
      <div className="overflow-x-auto">
        <table className="w-full text-xs">
          <thead>
            <tr className="text-start text-slate-500">
              <th className="p-3">File</th>
              <th className="p-3">{t('common.type')}</th>
              <th className="p-3">Language</th>
              <th className="p-3">Legacy</th>
              <th className="p-3">Smart</th>
              <th className="p-3">{t('common.strategy')}</th>
              <th className="p-3">Valid</th>
            </tr>
          </thead>
          <tbody>
            {rows.length === 0 && <tr><td colSpan={7} className="p-4 text-slate-400">{t('performance.noChunkingRuns')}</td></tr>}
            {rows.map(row => (
              <tr key={row.id} className="border-t border-slate-100">
                <td className="p-3 min-w-64">
                  <p className="font-medium text-slate-700">{row.file_name}</p>
                  <p className="text-slate-400 mt-1">{formatTokens(row.text_chars)} chars</p>
                </td>
                <td className="p-3">{row.doc_type ?? t('common.unknown')}</td>
                <td className="p-3">{row.language ?? t('common.unknown')}</td>
                <td className="p-3">{formatTokens(row.legacy_chunks)}</td>
                <td className="p-3">{formatTokens(row.smart_chunks)}<span className="block text-slate-400">{row.chunk_delta >= 0 ? '+' : ''}{row.chunk_delta}</span></td>
                <td className="p-3">{row.smart_strategy ?? t('common.unknown')}</td>
                <td className={`p-3 ${row.smart_valid === false ? 'text-rose-700' : 'text-emerald-700'}`}>{row.smart_valid === false ? 'No' : 'Yes'}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </section>
  )
}

function PromptfooMetricsDashboard({
  runs,
  selectedRunId,
  onSelectRun,
  summary,
  breakdowns,
  failures,
  loading,
  error,
}: {
  runs: PromptfooRunSummary[]
  selectedRunId: string
  onSelectRun: (runId: string) => void
  summary: PromptfooRunSummary | null
  breakdowns: PromptfooBreakdownsResponse | null
  failures: PromptfooFailureRow[]
  loading: boolean
  error: string
}) {
  const { t } = useTranslation()
  if (loading) {
    return <div className="h-64 flex items-center justify-center text-sm text-slate-400">{t('performance.loadingPromptfoo')}</div>
  }

  if (error) {
    return <div className="rounded-lg border border-rose-200 bg-rose-50 px-4 py-3 text-sm text-rose-700">{error}</div>
  }

  if (runs.length === 0) {
    return (
      <div className="rounded-lg border border-slate-200 bg-white p-6 text-sm text-slate-500">
        {t('performance.noPromptfooRuns')}
      </div>
    )
  }

  return (
    <div className="space-y-6">
      <section className="bg-white border border-slate-200 rounded-lg p-4 shadow-sm">
        <div className="grid grid-cols-1 lg:grid-cols-[minmax(16rem,1.2fr)_2fr] gap-4">
          <FilterSelect
            label="Eval run"
            value={selectedRunId}
            onChange={onSelectRun}
            options={runs.map(run => ({ value: run.run_id, label: `${run.status} · ${formatDateTime(run.started_at)}` }))}
          />
          <div>
            <p className="text-xs font-semibold text-slate-500 mb-2">{t('performance.runStatistics')}</p>
            <div className="grid grid-cols-2 xl:grid-cols-4 gap-3">
              <RunStat label={t('performance.tests')} value={formatTokens(summary?.total_tests ?? null)} detail={`${formatTokens(summary?.passed_tests ?? null)} passed`} />
              <RunStat label={t('performance.passRate')} value={formatPercent(summary?.pass_rate ?? null)} detail={`${formatTokens(summary?.failed_tests ?? null)} failed`} />
              <RunStat label={t('common.score')} value={formatNumber(summary?.average_score ?? null)} detail="average" />
              <RunStat label={t('common.latency')} value={formatMs(summary?.avg_latency_ms ?? null)} detail={summary?.status ?? t('common.unknown')} />
            </div>
          </div>
        </div>
      </section>

      {summary ? (
        <>
          <PromptfooMetricCards summary={summary} />
          {summary.total_tests === 0 ? (
            <PromptfooRunErrorTable summary={summary} />
          ) : (
            <>
              <PromptfooBreakdownTables breakdowns={breakdowns} />
              <PromptfooFailureTable rows={failures} />
            </>
          )}
        </>
      ) : (
        <div className="rounded-lg border border-slate-200 bg-white p-6 text-sm text-slate-500">
          {t('performance.selectPromptfooRun')}
        </div>
      )}
    </div>
  )
}

function PromptfooMetricCards({ summary }: { summary: PromptfooRunSummary }) {
  const { t } = useTranslation()
  const cards = [
    { label: t('performance.tests'), value: formatTokens(summary.total_tests), detail: `${summary.passed_tests} passed · ${summary.failed_tests} failed`, tone: 'text-slate-800' },
    { label: t('performance.passRate'), value: formatPercent(summary.pass_rate), detail: 'overall suite health', tone: 'text-emerald-600' },
    { label: t('performance.averageScore'), value: formatNumber(summary.average_score), detail: t('performance.promptfooScore'), tone: 'text-blue-600' },
    { label: 'Failed tests', value: formatTokens(summary.failed_tests), detail: `${summary.total_assertion_failures} assertion failures`, tone: 'text-rose-600' },
    { label: t('common.latency'), value: formatMs(summary.avg_latency_ms), detail: 'average per test', tone: 'text-amber-600' },
    { label: t('performance.sources'), value: formatNumber(summary.avg_source_count), detail: t('performance.chunksUsed', { count: summary.total_chunks_used }), tone: 'text-fuchsia-600' },
    { label: t('common.status'), value: summary.status ?? t('common.unknown'), detail: `return code ${summary.return_code ?? '—'}`, tone: 'text-slate-700' },
    { label: t('common.started'), value: formatDateTime(summary.started_at), detail: `${t('common.completed')} ${formatDateTime(summary.completed_at)}`, tone: 'text-slate-700' },
  ]

  return (
    <section className="grid grid-cols-2 xl:grid-cols-4 gap-3">
      {cards.map(card => (
        <div key={card.label} className="bg-white border border-slate-200 rounded-lg p-4 shadow-sm min-h-28">
          <p className="text-xs text-slate-500">{card.label}</p>
          <p className={`text-2xl font-bold mt-2 ${card.tone}`}>{card.value}</p>
          <p className="text-xs text-slate-400 mt-1">{card.detail}</p>
        </div>
      ))}
    </section>
  )
}

function PromptfooBreakdownTables({ breakdowns }: { breakdowns: PromptfooBreakdownsResponse | null }) {
  const { t } = useTranslation()
  return (
    <div className="grid grid-cols-1 xl:grid-cols-3 gap-4">
      <PromptfooBreakdownTable title={t('performance.byCategory')} rows={breakdowns?.by_category ?? []} />
      <PromptfooBreakdownTable title={t('performance.byRole')} rows={breakdowns?.by_role ?? []} />
      <PromptfooBreakdownTable title={t('performance.byModel')} rows={breakdowns?.by_model ?? []} />
    </div>
  )
}

function PromptfooBreakdownTable({ title, rows }: { title: string; rows: PromptfooBreakdownRow[] }) {
  const { t } = useTranslation()
  return (
    <section className="bg-white border border-slate-200 rounded-lg shadow-sm overflow-hidden">
      <div className="px-4 py-3 border-b border-slate-100">
        <h2 className="text-sm font-semibold text-slate-700">{title}</h2>
      </div>
      <div className="overflow-x-auto">
        <table className="w-full text-xs">
          <thead>
            <tr className="text-start text-slate-500">
              <th className="p-3">Group</th>
              <th className="p-3">{t('performance.tests')}</th>
              <th className="p-3">{t('performance.passRate')}</th>
              <th className="p-3">{t('common.score')}</th>
              <th className="p-3">{t('common.latency')}</th>
            </tr>
          </thead>
          <tbody>
            {rows.length === 0 && <tr><td colSpan={5} className="p-4 text-slate-400">{t('performance.noPromptfooRuns')}</td></tr>}
            {rows.map(row => (
              <tr key={row.group} className="border-t border-slate-100">
                <td className="p-3 font-medium text-slate-700">{row.group}</td>
                <td className="p-3">{row.total_tests}</td>
                <td className="p-3">{formatPercent(row.pass_rate)}</td>
                <td className="p-3">{formatNumber(row.average_score)}</td>
                <td className="p-3">{formatMs(row.avg_latency_ms)}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </section>
  )
}

function PromptfooFailureTable({ rows }: { rows: PromptfooFailureRow[] }) {
  const { t } = useTranslation()
  return (
    <section className="bg-white border border-slate-200 rounded-lg shadow-sm overflow-hidden">
      <div className="px-4 py-3 border-b border-slate-100">
        <h2 className="text-sm font-semibold text-slate-700">{t('performance.failureExamples')}</h2>
      </div>
      <div className="overflow-x-auto">
        <table className="w-full text-xs align-top">
          <thead>
            <tr className="text-start text-slate-500">
              <th className="p-3">Test</th>
              <th className="p-3">{t('common.category')}</th>
              <th className="p-3">{t('common.score')}</th>
              <th className="p-3">{t('common.latency')}</th>
              <th className="p-3">Retrieval</th>
              <th className="p-3">Issue</th>
            </tr>
          </thead>
          <tbody>
            {rows.length === 0 && <tr><td colSpan={6} className="p-4 text-slate-400">{t('performance.noPromptfooRuns')}</td></tr>}
            {rows.map(row => (
              <tr key={row.test_index} className="border-t border-slate-100">
                <td className="p-3 min-w-64">
                  <p className="font-medium text-slate-700">{row.description ?? `Test ${row.test_index}`}</p>
                  <p className="text-slate-400 mt-1">{row.role ?? 'no role'} · {row.model_name ?? t('common.unknown')}</p>
                </td>
                <td className="p-3">{row.category ?? inferPromptfooCategory(row.description)}</td>
                <td className={`p-3 ${row.success ? 'text-emerald-700' : 'text-rose-700 font-semibold'}`}>{formatNumber(row.score)}</td>
                <td className="p-3">{formatMs(row.latency_ms)}</td>
                <td className="p-3">{row.chunks_used ?? '—'} {t('common.chunks')}<span className="block text-slate-400">{row.source_count ?? '—'} {t('common.sources')}</span></td>
                <td className="p-3 max-w-80 text-slate-600">{row.error_message || `${row.assertion_failures} assertion failure${row.assertion_failures === 1 ? '' : 's'}`}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </section>
  )
}

function PromptfooRunErrorTable({ summary }: { summary: PromptfooRunSummary }) {
  const { t } = useTranslation()
  const rows = [
    { label: 'Error', value: summary.error_message },
    { label: 'Stdout', value: summary.stdout_excerpt },
    { label: 'Stderr', value: summary.stderr_excerpt },
  ].filter(row => row.value)

  return (
    <section className="bg-white border border-slate-200 rounded-lg shadow-sm overflow-hidden">
      <div className="px-4 py-3 border-b border-slate-100">
        <h2 className="text-sm font-semibold text-slate-700">{t('performance.runErrors')}</h2>
      </div>
      <div className="overflow-x-auto">
        <table className="w-full text-xs">
          <tbody>
            {rows.length === 0 && <tr><td className="p-4 text-slate-400">{t('performance.noPromptfooRuns')}</td></tr>}
            {rows.map(row => (
              <tr key={row.label} className="border-t border-slate-100">
                <td className="p-3 font-medium text-slate-700 w-28">{row.label}</td>
                <td className="p-3 text-slate-600 whitespace-pre-wrap">{row.value}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </section>
  )
}

function ClassificationRunControlCard({
  runs,
  selectedRunId,
  onSelectRun,
  metrics,
}: {
  runs: ClassificationRunSummary[]
  selectedRunId: string
  onSelectRun: (runId: string) => void
  metrics: ClassificationModelMetrics | undefined
}) {
  const { t } = useTranslation()
  return (
    <section className="bg-white border border-slate-200 rounded-lg p-4 shadow-sm">
      <div className="grid grid-cols-1 lg:grid-cols-[minmax(16rem,1.2fr)_2fr] gap-4">
        <FilterSelect
          label="Eval run"
          value={selectedRunId}
          onChange={onSelectRun}
          options={runs.map(run => ({ value: run.run_id, label: `${run.model_name} · ${formatDateTime(run.started_at)}` }))}
        />
        <div>
          <p className="text-xs font-semibold text-slate-500 mb-2">{t('performance.runStatistics')}</p>
          <div className="grid grid-cols-2 xl:grid-cols-4 gap-3">
            <RunStat label={t('common.model')} value={metrics?.model_name ?? '—'} detail={metrics?.run_status ?? t('common.unknown')} />
            <RunStat label={t('common.documents')} value={formatTokens(metrics?.total_docs ?? null)} detail={metrics?.dataset_name ?? 'dataset'} />
            <RunStat label="Accuracy" value={formatPercent(metrics?.accuracy ?? null)} detail={`F1 ${formatPercent(metrics?.f1 ?? null)}`} />
            <RunStat label="Invalid JSON" value={formatPercent(metrics?.invalid_json_rate ?? null)} detail={`Errors ${formatPercent(metrics?.error_rate ?? null)}`} />
          </div>
        </div>
      </div>
    </section>
  )
}

function MeetingRunControlCard({
  runs,
  selectedRunId,
  onSelectRun,
  summary,
}: {
  runs: MeetingIntelligenceRunSummary[]
  selectedRunId: string
  onSelectRun: (runId: string) => void
  summary: MeetingIntelligenceRunSummary | null
}) {
  const { t } = useTranslation()
  return (
    <section className="bg-white border border-slate-200 rounded-lg p-4 shadow-sm">
      <div className="grid grid-cols-1 lg:grid-cols-[minmax(16rem,1.2fr)_2fr] gap-4">
        <FilterSelect
          label="Eval run"
          value={selectedRunId}
          onChange={onSelectRun}
          options={runs.map(run => ({ value: run.eval_run_id, label: `${run.model_name} · ${formatDateTime(run.started_at)}` }))}
        />
        <div>
          <p className="text-xs font-semibold text-slate-500 mb-2">{t('performance.runStatistics')}</p>
          <div className="grid grid-cols-2 xl:grid-cols-4 gap-3">
            <RunStat label={t('common.model')} value={summary?.model_name ?? '—'} detail={summary?.provider ?? 'provider'} />
            <RunStat label={t('common.meetings')} value={formatTokens(summary?.total_meetings ?? null)} detail={summary?.status ?? t('common.unknown')} />
            <RunStat label="Decision F1" value={formatPercent(summary?.decision_f1 ?? null)} detail={`Action ${formatPercent(summary?.action_item_f1 ?? null)}`} />
            <RunStat label="Latency" value={formatMs(summary?.avg_latency_ms ?? null)} detail={`Errors ${formatPercent(summary?.error_rate ?? null)}`} />
          </div>
        </div>
      </div>
    </section>
  )
}

function RunStat({ label, value, detail }: { label: string; value: string; detail: string }) {
  return (
    <div className="rounded-lg border border-slate-100 bg-slate-50 px-3 py-2 min-h-20">
      <p className="text-xs text-slate-500">{label}</p>
      <p className="text-sm font-semibold text-slate-800 mt-1 truncate">{value}</p>
      <p className="text-xs text-slate-400 mt-1 truncate">{detail}</p>
    </div>
  )
}

function MeetingMetricCards({ summary }: { summary: MeetingIntelligenceRunSummary }) {
  const { t } = useTranslation()
  const cards = [
    { label: t('common.meetings'), value: String(summary.total_meetings ?? 0), detail: t('performance.evaluatedFixtures'), tone: 'text-slate-800' },
    { label: 'Summary present', value: formatPercent(summary.summary_present_rate), detail: `${formatNumber(summary.avg_summary_words)} avg words`, tone: 'text-emerald-600' },
    { label: 'Decision F1', value: formatPercent(summary.decision_f1), detail: `P ${formatPercent(summary.decision_precision)} · R ${formatPercent(summary.decision_recall)}`, tone: 'text-blue-600' },
    { label: 'Action Item F1', value: formatPercent(summary.action_item_f1), detail: `P ${formatPercent(summary.action_item_precision)} · R ${formatPercent(summary.action_item_recall)}`, tone: 'text-amber-600' },
    { label: 'Open Question F1', value: formatPercent(summary.open_question_f1), detail: `P ${formatPercent(summary.open_question_precision)} · R ${formatPercent(summary.open_question_recall)}`, tone: 'text-fuchsia-600' },
    { label: 'Speaker attribution', value: formatPercent(summary.speaker_attribution_accuracy), detail: 'known owner accuracy', tone: 'text-cyan-600' },
    { label: 'Quote support', value: formatPercent(summary.source_quote_support_rate), detail: 'predicted items supported', tone: 'text-violet-600' },
    { label: 'Reliability', value: `${formatPercent(summary.invalid_json_rate)} / ${formatPercent(summary.error_rate)}`, detail: `invalid JSON / errors · avg ${formatMs(summary.avg_latency_ms)}`, tone: 'text-slate-700' },
  ]

  return (
    <section className="grid grid-cols-2 xl:grid-cols-4 gap-3">
      {cards.map(card => (
        <div key={card.label} className="bg-white border border-slate-200 rounded-lg p-4 shadow-sm min-h-28">
          <p className="text-xs text-slate-500">{card.label}</p>
          <p className={`text-2xl font-bold mt-2 ${card.tone}`}>{card.value}</p>
          <p className="text-xs text-slate-400 mt-1">{card.detail}</p>
        </div>
      ))}
    </section>
  )
}

function MeetingBreakdownTables({
  breakdowns,
}: {
  breakdowns: MeetingIntelligenceBreakdownsResponse | null
}) {
  const { t } = useTranslation()
  return (
    <div className="grid grid-cols-1 xl:grid-cols-3 gap-4">
      <BreakdownTable title={t('performance.f1ByLanguage')} rows={breakdowns?.by_language ?? []} />
      <BreakdownTable title={t('performance.f1ByNoise')} rows={breakdowns?.by_noise_level ?? []} />
      <BreakdownTable title={t('performance.f1ByType')} rows={breakdowns?.by_meeting_type ?? []} />
    </div>
  )
}

function BreakdownTable({ title, rows }: { title: string; rows: MeetingIntelligenceBreakdown[] }) {
  const { t } = useTranslation()
  return (
    <section className="bg-white border border-slate-200 rounded-lg shadow-sm overflow-hidden">
      <div className="px-4 py-3 border-b border-slate-100">
        <h2 className="text-sm font-semibold text-slate-700">{title}</h2>
      </div>
      <div className="overflow-x-auto">
        <table className="w-full text-xs">
          <thead>
            <tr className="text-start text-slate-500">
              <th className="p-3">Group</th>
              <th className="p-3">Decision</th>
              <th className="p-3">Action</th>
              <th className="p-3">Open Q</th>
            </tr>
          </thead>
          <tbody>
            {rows.length === 0 && (
              <tr><td colSpan={4} className="p-4 text-slate-400">{t('performance.noMeetingResults')}</td></tr>
            )}
            {rows.map(row => (
              <tr key={row.group ?? `${row.language}-${row.meeting_type}-${row.noise_level}`} className="border-t border-slate-100">
                <td className="p-3 font-medium text-slate-700">{row.group ?? row.language ?? row.meeting_type ?? row.noise_level ?? t('common.unknown')}</td>
                <td className="p-3">{formatPercent(row.decision_f1)}</td>
                <td className="p-3">{formatPercent(row.action_item_f1)}</td>
                <td className="p-3">{formatPercent(row.open_question_f1)}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </section>
  )
}

function MeetingModelComparison({ runs }: { runs: MeetingIntelligenceRunSummary[] }) {
  const { t } = useTranslation()
  return (
    <section className="bg-white border border-slate-200 rounded-lg shadow-sm overflow-hidden">
      <div className="px-4 py-3 border-b border-slate-100">
        <h2 className="text-sm font-semibold text-slate-700">Model Comparison</h2>
        <p className="text-xs text-slate-400 mt-0.5">{t('performance.meetingIntelligence')}</p>
      </div>
      <div className="overflow-x-auto">
        <table className="w-full text-xs">
          <thead>
            <tr className="text-start text-slate-500">
              <th className="p-3">{t('common.model')}</th>
              <th className="p-3">{t('common.meetings')}</th>
              <th className="p-3">Decision F1</th>
              <th className="p-3">Action F1</th>
              <th className="p-3">Open Q F1</th>
              <th className="p-3">Errors</th>
            </tr>
          </thead>
          <tbody>
            {runs.slice(0, 8).map(run => (
              <tr key={run.eval_run_id} className="border-t border-slate-100">
                <td className="p-3 font-medium text-slate-700">{run.model_name}</td>
                <td className="p-3">{run.total_meetings}</td>
                <td className="p-3">{formatPercent(run.decision_f1)}</td>
                <td className="p-3">{formatPercent(run.action_item_f1)}</td>
                <td className="p-3">{formatPercent(run.open_question_f1)}</td>
                <td className="p-3">{formatPercent(run.error_rate)}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </section>
  )
}

function FailureExamples({ examples }: { examples: MeetingIntelligenceExample[] }) {
  const { t } = useTranslation()
  return (
    <section className="bg-white border border-slate-200 rounded-lg shadow-sm overflow-hidden">
      <div className="px-4 py-3 border-b border-slate-100">
        <h2 className="text-sm font-semibold text-slate-700">{t('performance.failureExamples')}</h2>
        <p className="text-xs text-slate-400 mt-0.5">Failed or weak examples for compact review.</p>
      </div>
      <div className="overflow-x-auto">
        <table className="w-full text-xs align-top">
          <thead>
            <tr className="text-start text-slate-500">
              <th className="p-3">{t('common.meetings')}</th>
              <th className="p-3">{t('common.task')}</th>
              <th className="p-3">Gold Preview</th>
              <th className="p-3">Predicted Preview</th>
              <th className="p-3">Error</th>
            </tr>
          </thead>
          <tbody>
            {examples.length === 0 && (
              <tr><td colSpan={5} className="p-4 text-slate-400">{t('performance.noMeetingResults')}</td></tr>
            )}
            {examples.map((example, index) => (
              <tr key={`${example.minio_key}-${index}`} className="border-t border-slate-100">
                <td className="p-3 min-w-52">
                  <p className="font-medium text-slate-700">{example.meeting_title ?? 'Untitled meeting'}</p>
                  <p className="text-slate-400 mt-1">{example.language ?? t('common.unknown')} · {example.meeting_type ?? t('common.unknown')} · {example.noise_level ?? t('common.unknown')}</p>
                </td>
                <td className="p-3 font-medium text-slate-600">{example.task_with_failure ?? 'review'}</td>
                <td className="p-3 text-slate-500 max-w-64">{previewJson(example.gold_action_items?.length ? example.gold_action_items : example.gold_decisions)}</td>
                <td className="p-3 text-slate-500 max-w-64">{previewJson(example.action_items_pred?.length ? example.action_items_pred : example.decisions_pred)}</td>
                <td className="p-3 text-rose-600 max-w-64">{example.error_message || example.parse_error || 'Low metric score'}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </section>
  )
}

function ELibraryMetricSections({ metrics }: { metrics: ClassificationModelMetrics }) {
  return (
    <div className="space-y-4">
      <MetricSection
        title="Classification"
        cards={[
          { label: 'Accuracy', value: formatPercent(metrics.accuracy), tone: 'text-emerald-600', detail: `${metrics.total_docs} evaluated docs` },
          { label: 'Precision', value: formatPercent(metrics.precision), tone: 'text-blue-600', detail: 'macro average' },
          { label: 'Recall', value: formatPercent(metrics.recall), tone: 'text-amber-600', detail: 'macro average' },
          { label: 'F1', value: formatPercent(metrics.f1), tone: 'text-fuchsia-600', detail: 'macro average' },
        ]}
      >
        <div className="grid grid-cols-1 xl:grid-cols-2 gap-4">
          <ConfusionMatrixCard
            title="Document Type Confusion Matrix"
            matrix={metrics.doc_type.confusion_matrix}
          />
          <ConfusionMatrixCard
            title="Sensitivity Confusion Matrix"
            matrix={metrics.sensitivity.confusion_matrix}
          />
        </div>
      </MetricSection>
      <MetricSection
        title="Entity Recognition"
        cards={[
          { label: 'Precision', value: formatPercent(metrics.entity_recognition?.precision ?? null), tone: 'text-blue-600', detail: 'entity-level fuzzy/alias match' },
          { label: 'Recall', value: formatPercent(metrics.entity_recognition?.recall ?? null), tone: 'text-amber-600', detail: 'gold entity coverage' },
          { label: 'F1', value: formatPercent(metrics.entity_recognition?.f1 ?? null), tone: 'text-emerald-600', detail: 'entity extraction quality' },
        ]}
      />
      <MetricSection
        title="Keyword Extraction"
        cards={[
          { label: `Precision@${metrics.keyword_extraction?.k ?? 'k'}`, value: formatPercent(metrics.keyword_extraction?.precision_at_k ?? null), tone: 'text-blue-600', detail: 'top-k predicted keywords' },
          { label: `Recall@${metrics.keyword_extraction?.k ?? 'k'}`, value: formatPercent(metrics.keyword_extraction?.recall_at_k ?? null), tone: 'text-amber-600', detail: 'gold keyword coverage' },
          { label: `F1@${metrics.keyword_extraction?.k ?? 'k'}`, value: formatPercent(metrics.keyword_extraction?.f1_at_k ?? null), tone: 'text-emerald-600', detail: 'normalized + semantic match' },
          { label: 'Jaccard', value: formatPercent(metrics.keyword_extraction?.jaccard ?? null), tone: 'text-fuchsia-600', detail: 'set overlap at k' },
        ]}
      />
      <MetricSection
        title="Summarization"
        cards={[
          { label: 'Overall', value: formatPercent(metrics.summarization?.overall_score ?? null), tone: 'text-emerald-600', detail: 'judge composite score' },
          { label: 'Coverage', value: formatPercent(metrics.summarization?.coverage_score ?? null), tone: 'text-blue-600', detail: 'key facts retained' },
          { label: 'No hallucination', value: formatPercent(metrics.summarization?.no_hallucination_score ?? null), tone: 'text-rose-600', detail: 'unsupported facts avoided' },
          { label: 'Sensitivity', value: formatPercent(metrics.summarization?.sensitivity_compliance_score ?? null), tone: 'text-amber-600', detail: 'compliance details preserved' },
          { label: 'Clarity', value: formatPercent(metrics.summarization?.clarity_conciseness_score ?? null), tone: 'text-slate-700', detail: 'clear, concise wording' },
          { label: 'Obligations', value: formatPercent(metrics.summarization?.obligations_score ?? null), tone: 'text-fuchsia-600', detail: 'dates, parties, risks' },
        ]}
      />
    </div>
  )
}

function MetricSection({
  title,
  cards,
  children,
}: {
  title: string
  cards: { label: string; value: string; tone: string; detail: string }[]
  children?: ReactNode
}) {
  return (
    <section className="space-y-3">
      <h2 className="text-sm font-semibold text-slate-700">{title}</h2>
      <div className="grid grid-cols-2 lg:grid-cols-3 xl:grid-cols-6 gap-3">
        {cards.map(card => (
          <div key={card.label} className="bg-white border border-slate-200 rounded-lg p-4 shadow-sm min-h-28">
            <p className="text-xs text-slate-500">{card.label}</p>
            <p className={`text-2xl font-bold mt-2 ${card.tone}`}>{card.value}</p>
            <p className="text-xs text-slate-400 mt-1">{card.detail}</p>
          </div>
        ))}
      </div>
      {children}
    </section>
  )
}

function ConfusionMatrixCard({
  title,
  matrix,
}: {
  title: string
  matrix: Record<string, Record<string, number>>
}) {
  const labels = useMemo(() => {
    const set = new Set<string>()
    Object.entries(matrix ?? {}).forEach(([actual, preds]) => {
      set.add(actual)
      Object.keys(preds ?? {}).forEach(pred => set.add(pred))
    })
    return Array.from(set).sort()
  }, [matrix])

  return (
    <section className="bg-white border border-slate-200 rounded-lg shadow-sm overflow-hidden">
      <div className="px-4 py-3 border-b border-slate-100">
        <h2 className="text-sm font-semibold text-slate-700">{title}</h2>
      </div>
      <div className="overflow-x-auto p-4">
        {labels.length === 0 ? (
          <p className="text-sm text-slate-400">No matrix data available.</p>
        ) : (
          <table className="w-full text-xs border-separate border-spacing-0">
            <thead>
              <tr>
                <th className="text-start font-medium text-slate-400 p-2">Actual \ Pred</th>
                {labels.map(label => (
                  <th key={label} className="font-medium text-slate-500 p-2 capitalize">{label}</th>
                ))}
              </tr>
            </thead>
            <tbody>
              {labels.map(actual => (
                <tr key={actual}>
                  <th className="text-start font-medium text-slate-600 p-2 capitalize">{actual}</th>
                  {labels.map(pred => {
                    const value = matrix?.[actual]?.[pred] ?? 0
                    const correct = actual === pred
                    return (
                      <td
                        key={pred}
                        className={`text-center p-2 border-t border-slate-100 ${
                          correct && value > 0 ? 'bg-emerald-50 text-emerald-700 font-semibold' : value > 0 ? 'bg-rose-50 text-rose-700 font-semibold' : 'text-slate-300'
                        }`}
                      >
                        {value}
                      </td>
                    )
                  })}
                </tr>
              ))}
            </tbody>
          </table>
        )}
      </div>
    </section>
  )
}

function ComparisonCard({
  models,
  selected,
  onToggle,
  onCompare,
  comparison,
}: {
  models: ClassificationModelInfo[]
  selected: string[]
  onToggle: (model: string) => void
  onCompare: () => void
  comparison: ClassificationModelMetrics[]
}) {
  return (
    <section className="bg-white border border-slate-200 rounded-lg shadow-sm">
      <div className="px-4 py-3 border-b border-slate-100 flex items-center justify-between gap-3 flex-wrap">
        <div>
          <h2 className="text-sm font-semibold text-slate-700">Model Comparison</h2>
          <p className="text-xs text-slate-400 mt-0.5">Select multiple LLMs and compare quality, reliability, and latency.</p>
        </div>
        <button
          onClick={onCompare}
          disabled={selected.length === 0}
          className="px-4 py-2 rounded-lg bg-slate-900 text-white text-sm disabled:opacity-40 disabled:cursor-not-allowed"
        >
          Compare
        </button>
      </div>

      <div className="p-4 space-y-4">
        <div className="flex flex-wrap gap-2">
          {models.map(model => (
            <label
              key={model.model_name}
              className={`flex items-center gap-2 px-3 py-2 rounded-lg border text-sm cursor-pointer ${
                selected.includes(model.model_name)
                  ? 'border-emerald-300 bg-emerald-50 text-emerald-800'
                  : 'border-slate-200 text-slate-600 hover:border-slate-400'
              }`}
            >
              <input
                type="checkbox"
                checked={selected.includes(model.model_name)}
                onChange={() => onToggle(model.model_name)}
                className="accent-emerald-600"
              />
              {model.model_name}
            </label>
          ))}
        </div>

        {comparison.length > 0 && <ComparisonTable metrics={comparison} />}
      </div>
    </section>
  )
}

function ComparisonTable({ metrics }: { metrics: ClassificationModelMetrics[] }) {
  return (
    <div className="overflow-x-auto">
      <table className="w-full text-sm border-separate border-spacing-0">
        <thead>
          <tr>
            <th className="text-start text-xs font-semibold text-slate-500 p-2 w-56">Metric</th>
            {metrics.map(model => (
              <th key={model.model_name} className="text-start text-xs font-semibold text-slate-500 p-2 min-w-40">
                <span className="block text-slate-600">{model.model_name}</span>
                <span className="block font-normal text-slate-400 mt-1">{formatDateTime(model.run_started_at)}</span>
              </th>
            ))}
          </tr>
        </thead>
        <tbody>
          {COMPARISON_ROWS.map(row => (
            <ComparisonMetricRow key={row.id} row={row} metrics={metrics} />
          ))}
        </tbody>
      </table>
    </div>
  )
}

function ComparisonMetricRow({
  row,
  metrics,
}: {
  row: ComparisonRow
  metrics: ClassificationModelMetrics[]
}) {
  const values = metrics.map(model => row.value(model))
  const best = bestValue(values, row.higher)

  return (
    <tr>
      <th className="text-start font-medium text-slate-700 p-2 border-t border-slate-100">{row.label}</th>
      {metrics.map((model, index) => {
        const value = values[index]
        const isBest = value !== null && best !== null && value === best
        return (
          <td key={model.model_name} className={`p-2 border-t border-slate-100 ${isBest ? 'bg-emerald-50 text-emerald-800 font-semibold' : 'text-slate-600'}`}>
            {row.format(value)}
          </td>
        )
      })}
    </tr>
  )
}

function bestValue(values: Array<number | null>, higher: boolean): number | null {
  const filtered = values.filter((value): value is number => value !== null)
  if (filtered.length === 0) return null
  return higher ? Math.max(...filtered) : Math.min(...filtered)
}

function unique(values: string[]): string[] {
  return Array.from(new Set(values.filter(Boolean))).sort()
}

function previewJson(value: unknown): string {
  if (!value) return '—'
  const text = typeof value === 'string' ? value : JSON.stringify(value)
  return text.length > 180 ? `${text.slice(0, 180)}...` : text
}

function chunkingLowerIsBetter(metricName: string): boolean {
  return ['pct_small', 'pct_large', 'pct_missing', 'processing_time', 'storage', 'embedding_calls'].some(token => metricName.includes(token))
}

function formatChunkingMetric(metricName: string, value: number | null): string {
  if (value === null || Number.isNaN(value)) return '—'
  if (metricName.includes('pct_') || metricName.endsWith('_score')) return formatPercent(value)
  if (metricName.includes('processing_time')) return formatMs(value)
  if (metricName.includes('storage') || metricName.includes('embedding_calls') || metricName.includes('chunks')) return formatTokens(value)
  if (Math.abs(value) >= 100) return formatTokens(value)
  return value.toFixed(4)
}

function formatNumber(value: number | null): string {
  if (value === null || Number.isNaN(value)) return '—'
  return value.toFixed(1)
}

function formatTokens(value: number | null): string {
  if (value === null || Number.isNaN(value)) return '—'
  return Intl.NumberFormat(undefined, { maximumFractionDigits: 0 }).format(value)
}

function formatWh(value: number | null): string {
  if (value === null || Number.isNaN(value)) return '—'
  if (Math.abs(value) >= 1000) return `${(value / 1000).toFixed(2)} kWh`
  return `${value.toFixed(2)} Wh`
}

function formatCo2e(value: number | null): string {
  if (value === null || Number.isNaN(value)) return '—'
  if (Math.abs(value) >= 1000) return `${(value / 1000).toFixed(2)} kg`
  return `${value.toFixed(2)} g`
}

function formatPercent(value: number | null): string {
  if (value === null || Number.isNaN(value)) return '—'
  return `${(value * 100).toFixed(1)}%`
}

function formatMs(value: number | null): string {
  if (value === null || Number.isNaN(value)) return '—'
  return `${Math.round(value)} ms`
}

function formatDateTime(value: string | null): string {
  if (!value) return '—'
  const date = new Date(value)
  if (Number.isNaN(date.getTime())) return '—'
  return date.toLocaleString(undefined, {
    year: 'numeric',
    month: 'short',
    day: '2-digit',
    hour: '2-digit',
    minute: '2-digit',
  })
}

function inferPromptfooCategory(description: string | null): string {
  if (!description) return 'Uncategorized'
  const [category] = description.split(':')
  return category?.trim() || 'Uncategorized'
}
