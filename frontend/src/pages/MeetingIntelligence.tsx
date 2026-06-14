import { useEffect, useMemo, useState } from 'react'
import { useTranslation } from 'react-i18next'
import { EvaluationMeeting, EvaluationMeetingSpeaker } from '../types'
import { fetchEvaluationMeetings } from '../api/client'

const MEETING_TYPE_STYLES: Record<string, string> = {
  executive_strategy: 'bg-indigo-100 text-indigo-700',
  budget_planning: 'bg-amber-100 text-amber-700',
  risk_review: 'bg-red-100 text-red-700',
  product_planning: 'bg-blue-100 text-blue-700',
  operations_review: 'bg-teal-100 text-teal-700',
  customer_escalation: 'bg-pink-100 text-pink-700',
  data_governance_review: 'bg-purple-100 text-purple-700',
}

const NOISE_STYLES: Record<string, string> = {
  clean: 'bg-green-100 text-green-700',
  low: 'bg-slate-100 text-slate-600',
  medium: 'bg-yellow-100 text-yellow-700',
  high: 'bg-orange-100 text-orange-700',
}

function humanize(value: string | null | undefined) {
  if (!value) return ''
  return value.replace(/_/g, ' ')
}

function speakerName(speaker: EvaluationMeetingSpeaker) {
  return speaker.display_name ?? speaker.name ?? speaker.speaker_name ?? speaker.speaker_id ?? speaker.id ?? ''
}

function speakerDesignation(speaker: EvaluationMeetingSpeaker) {
  return speaker.designation ?? speaker.role ?? speaker.title ?? ''
}

function speakerLabel(speaker: EvaluationMeetingSpeaker, designationsByName?: Record<string, string[]>) {
  const name = speakerName(speaker)
  const designation = speakerDesignation(speaker)
  if (!designation) return name
  if (designationsByName && designationsByName[name]?.length !== 1) return name
  return `${name}, ${designation}`
}

function speakerLookup(meeting: EvaluationMeeting, designationsByName: Record<string, string[]>) {
  const lookup: Record<string, string> = {}
  for (const speaker of meeting.speakers ?? []) {
    const label = speakerLabel(speaker, designationsByName)
    for (const key of [speaker.speaker_id, speaker.id, speaker.name, speaker.display_name, speaker.speaker_name]) {
      if (key) lookup[key] = label
    }
  }
  return lookup
}

function TypeBadge({ type }: { type: string }) {
  return (
    <span className={`text-xs font-medium px-2 py-0.5 rounded-full capitalize ${MEETING_TYPE_STYLES[type] ?? 'bg-slate-100 text-slate-600'}`}>
      {humanize(type)}
    </span>
  )
}

function NoiseBadge({ level }: { level: string | null }) {
  if (!level) return null
  return (
    <span className={`text-xs font-medium px-2 py-0.5 rounded-full capitalize ${NOISE_STYLES[level] ?? 'bg-slate-100 text-slate-600'}`}>
      {humanize(level)}
    </span>
  )
}

function StatsBar({ meetings }: { meetings: EvaluationMeeting[] }) {
  const { t } = useTranslation()
  const stats = useMemo(() => {
    const types = new Set<string>()
    const speakers = new Set<string>()
    let decisions = 0
    let actions = 0
    for (const meeting of meetings) {
      types.add(meeting.meeting_type)
      decisions += meeting.gold_decisions?.length ?? 0
      actions += meeting.gold_action_items?.length ?? 0
      for (const speaker of meeting.speakers ?? []) speakers.add(speakerName(speaker))
    }
    return { types: types.size, speakers: speakers.size, decisions, actions }
  }, [meetings])

  return (
    <div className="grid grid-cols-2 sm:grid-cols-5 gap-3 mb-6">
      <div className="bg-white rounded-xl p-4 border border-slate-200 shadow-sm">
        <p className="text-2xl font-bold text-slate-800">{meetings.length}</p>
        <p className="text-xs text-slate-500 mt-0.5">{t('meetings.totalMeetings')}</p>
      </div>
      <div className="bg-white rounded-xl p-4 border border-slate-200 shadow-sm">
        <p className="text-2xl font-bold text-blue-600">{stats.types}</p>
        <p className="text-xs text-slate-500 mt-0.5">{t('meetings.meetingTypes')}</p>
        <p className="text-xs text-slate-400 mt-1">{t('meetings.fixtureCategories')}</p>
      </div>
      <div className="bg-white rounded-xl p-4 border border-slate-200 shadow-sm">
        <p className="text-2xl font-bold text-indigo-600">{stats.speakers}</p>
        <p className="text-xs text-slate-500 mt-0.5">{t('meetings.speakers')}</p>
        <p className="text-xs text-slate-400 mt-1">{t('meetings.namedParticipants')}</p>
      </div>
      <div className="bg-white rounded-xl p-4 border border-slate-200 shadow-sm">
        <p className="text-2xl font-bold text-amber-500">{stats.actions}</p>
        <p className="text-xs text-slate-500 mt-0.5">{t('meetings.actionItems')}</p>
        <p className="text-xs text-slate-400 mt-1">{t('meetings.expectedExtractions')}</p>
      </div>
      <div className="bg-white rounded-xl p-4 border border-slate-200 shadow-sm">
        <p className="text-2xl font-bold text-green-600">{stats.decisions}</p>
        <p className="text-xs text-slate-500 mt-0.5">{t('meetings.decisions')}</p>
        <p className="text-xs text-slate-400 mt-1">{t('meetings.expectedOutcomes')}</p>
      </div>
    </div>
  )
}

function DetailList({
  title,
  items,
  speakers,
}: {
  title: string
  items: unknown[]
  speakers: Record<string, string>
}) {
  const { t } = useTranslation()
  return (
    <section>
      <h3 className="text-xs font-semibold text-slate-500 uppercase tracking-wide mb-2">{title}</h3>
      {items.length === 0 ? (
        <p className="text-xs text-slate-400">{t('meetings.noneCaptured')}</p>
      ) : (
        <div className="space-y-2">
          {items.map((item, index) => (
            <div key={index} className="bg-slate-50 rounded-lg p-3 text-xs text-slate-700">
              {renderDetailItem(item, speakers)}
            </div>
          ))}
        </div>
      )}
    </section>
  )
}

function renderDetailItem(item: unknown, speakers: Record<string, string>) {
  if (!item || typeof item !== 'object') return <p>{String(item)}</p>
  const entries = Object.entries(item as Record<string, unknown>).filter(([, value]) => value !== null && value !== '')
  return (
    <div className="space-y-1.5">
      {entries.map(([key, value]) => (
        <div key={key}>
          <span className="text-slate-400 capitalize">{humanize(key)}: </span>
          <span className={key === 'source_quote' ? 'italic text-slate-600' : 'text-slate-700'}>
            {formatDetailValue(value, speakers)}
          </span>
        </div>
      ))}
    </div>
  )
}

function formatDetailValue(value: unknown, speakers: Record<string, string>) {
  if (typeof value === 'string') return speakers[value] ?? value
  if (typeof value === 'object') return JSON.stringify(value)
  return String(value)
}

function MeetingDrawer({
  meeting,
  speakerDesignations,
  onClose,
}: {
  meeting: EvaluationMeeting
  speakerDesignations: Record<string, string[]>
  onClose: () => void
}) {
  const { t } = useTranslation()
  const speakers = speakerLookup(meeting, speakerDesignations)

  return (
    <div className="fixed inset-0 z-50 flex justify-end rtl:justify-start" onClick={onClose}>
      <div
        className="w-full max-w-2xl bg-white h-full shadow-2xl overflow-y-auto flex flex-col"
        onClick={e => e.stopPropagation()}
      >
        <div className="sticky top-0 bg-white border-b border-slate-200 px-6 py-4 flex items-start justify-between gap-3">
          <div className="flex-1 min-w-0">
            <p className="font-semibold text-slate-800 text-sm leading-snug break-words">{meeting.meeting_title}</p>
            <div className="flex items-center gap-2 mt-2 flex-wrap">
              <TypeBadge type={meeting.meeting_type} />
              <NoiseBadge level={meeting.noise_level} />
              <span className="text-xs bg-slate-100 text-slate-500 px-2 py-0.5 rounded-full">{meeting.language.toUpperCase()}</span>
            </div>
          </div>
          <button onClick={onClose} className="text-slate-400 hover:text-slate-700 text-xl leading-none mt-0.5" aria-label={t('common.clear')}>x</button>
        </div>

        <div className="p-6 space-y-6">
          <section>
            <h3 className="text-xs font-semibold text-slate-500 uppercase tracking-wide mb-2">{t('common.summary')}</h3>
            <p className="text-sm text-slate-700 leading-relaxed">{meeting.gold_summary ?? t('meetings.noSummary')}</p>
          </section>

          <section>
            <h3 className="text-xs font-semibold text-slate-500 uppercase tracking-wide mb-2">{t('meetings.speakers')}</h3>
            <div className="flex flex-wrap gap-1.5">
              {(meeting.speakers ?? []).map(speaker => (
                <span key={`${speakerName(speaker)}-${speakerDesignation(speaker)}`} className="text-xs bg-blue-50 text-blue-700 border border-blue-200 px-2 py-0.5 rounded-full">
                  {speakerLabel(speaker, speakerDesignations)}
                </span>
              ))}
            </div>
          </section>

          <DetailList title={t('meetings.keyDecisions')} items={meeting.gold_decisions ?? []} speakers={speakers} />
          <DetailList title={t('meetings.actionItems')} items={meeting.gold_action_items ?? []} speakers={speakers} />
          <DetailList title={t('meetings.openQuestions')} items={meeting.gold_open_questions ?? []} speakers={speakers} />

          <section>
            <h3 className="text-xs font-semibold text-slate-500 uppercase tracking-wide mb-2">{t('meetings.analysisInfo')}</h3>
            <div className="bg-slate-50 rounded-lg p-3 space-y-1 text-xs text-slate-700">
              <div className="flex justify-between gap-3">
                <span className="text-slate-500">{t('meetings.duration')}</span>
                <span>{meeting.duration_minutes} min</span>
              </div>
              <div className="flex justify-between gap-3">
                <span className="text-slate-500">{t('meetings.modelUsed')}</span>
                <span>{meeting.model_name}</span>
              </div>
              <div className="flex justify-between gap-3">
                <span className="text-slate-500">{t('common.storageKey')}</span>
                <span className="font-mono text-slate-600 truncate max-w-80">{meeting.minio_key}</span>
              </div>
            </div>
          </section>
        </div>
      </div>
    </div>
  )
}

export default function MeetingIntelligence() {
  const { t } = useTranslation()
  const [meetings, setMeetings] = useState<EvaluationMeeting[]>([])
  const [loading, setLoading] = useState(true)
  const [error, setError] = useState('')
  const [search, setSearch] = useState('')
  const [filterSpeaker, setFilterSpeaker] = useState('')
  const [filterType, setFilterType] = useState('')
  const [filterLanguage, setFilterLanguage] = useState('')
  const [selected, setSelected] = useState<EvaluationMeeting | null>(null)

  useEffect(() => {
    setLoading(true)
    fetchEvaluationMeetings()
      .then(setMeetings)
      .catch(err => {
        console.error(err)
        setError(t('meetings.loadError'))
      })
      .finally(() => setLoading(false))
  }, [t])

  const speakerDesignations = useMemo(() => {
    const byName: Record<string, Set<string>> = {}
    for (const meeting of meetings) {
      for (const speaker of meeting.speakers ?? []) {
        const name = speakerName(speaker)
        const designation = speakerDesignation(speaker)
        if (!designation) continue
        if (!byName[name]) byName[name] = new Set()
        byName[name].add(designation)
      }
    }
    return Object.fromEntries(
      Object.entries(byName).map(([name, designations]) => [name, Array.from(designations).sort()])
    )
  }, [meetings])

  const speakerOptions = useMemo(() => {
    return Array.from(new Set(meetings.flatMap(meeting => (meeting.speakers ?? []).map(speaker => speakerLabel(speaker, speakerDesignations))))).sort()
  }, [meetings, speakerDesignations])

  const typeOptions = useMemo(() => {
    return Array.from(new Set(meetings.map(meeting => meeting.meeting_type))).sort()
  }, [meetings])

  const languageOptions = useMemo(() => {
    return Array.from(new Set(meetings.map(meeting => meeting.language))).sort()
  }, [meetings])

  const filtered = useMemo(() => {
    const q = search.toLowerCase()
    return meetings.filter(meeting => {
      const speakers = (meeting.speakers ?? []).map(speakerName)
      const speakerLabels = (meeting.speakers ?? []).map(speaker => speakerLabel(speaker, speakerDesignations))
      if (filterSpeaker && !speakerLabels.includes(filterSpeaker)) return false
      if (filterType && meeting.meeting_type !== filterType) return false
      if (filterLanguage && meeting.language !== filterLanguage) return false
      if (q && !meeting.meeting_title.toLowerCase().includes(q) &&
          !meeting.gold_summary?.toLowerCase().includes(q) &&
          !meeting.meeting_type.toLowerCase().includes(q) &&
          !meeting.language.toLowerCase().includes(q) &&
          !speakerLabels.some(name => name.toLowerCase().includes(q)) &&
          !speakers.some(name => name.toLowerCase().includes(q)) &&
          !meeting.gold_action_items?.some(item => JSON.stringify(item).toLowerCase().includes(q)) &&
          !meeting.gold_decisions?.some(item => JSON.stringify(item).toLowerCase().includes(q))) return false
      return true
    })
  }, [meetings, search, filterSpeaker, filterType, filterLanguage, speakerDesignations])

  const clearFilters = () => {
    setSearch('')
    setFilterSpeaker('')
    setFilterType('')
    setFilterLanguage('')
  }

  return (
    <div className="flex-1 overflow-y-auto bg-slate-50">
      <div className="bg-white border-b border-slate-200 px-6 py-5">
        <h1 className="text-xl font-semibold text-slate-800">{t('meetings.title')}</h1>
        <p className="text-sm text-slate-500 mt-0.5">{t('meetings.subtitle')}</p>
      </div>

      <div className="p-6">
        {loading ? (
          <div className="flex items-center justify-center h-64 text-slate-400 text-sm">{t('meetings.loading')}</div>
        ) : error ? (
          <div className="text-center py-16 text-red-500 text-sm">{error}</div>
        ) : (
          <>
            <StatsBar meetings={meetings} />

            <div className="flex flex-col sm:flex-row gap-3 mb-5">
              <div className="relative flex-1">
                <svg className="absolute start-3 top-1/2 -translate-y-1/2 w-4 h-4 text-slate-400" fill="none" stroke="currentColor" viewBox="0 0 24 24">
                  <path strokeLinecap="round" strokeLinejoin="round" strokeWidth={2} d="M21 21l-4.35-4.35M17 11A6 6 0 1 1 5 11a6 6 0 0 1 12 0z" />
                </svg>
                <input
                  type="text"
                  placeholder={t('meetings.searchPlaceholder')}
                  value={search}
                  onChange={e => setSearch(e.target.value)}
                  className="w-full ps-9 pe-4 py-2 text-sm border border-slate-300 rounded-lg focus:outline-none focus:ring-2 focus:ring-blue-500"
                />
              </div>
              <select
                value={filterSpeaker}
                onChange={e => setFilterSpeaker(e.target.value)}
                className="text-sm border border-slate-300 rounded-lg px-3 py-2 focus:outline-none focus:ring-2 focus:ring-blue-500 bg-white sm:max-w-52"
              >
                <option value="">{t('meetings.allSpeakers')}</option>
                {speakerOptions.map(name => <option key={name} value={name}>{name}</option>)}
              </select>
              <select
                value={filterType}
                onChange={e => setFilterType(e.target.value)}
                className="text-sm border border-slate-300 rounded-lg px-3 py-2 focus:outline-none focus:ring-2 focus:ring-blue-500 bg-white sm:max-w-44"
              >
                <option value="">{t('meetings.allTypes')}</option>
                {typeOptions.map(type => <option key={type} value={type}>{humanize(type)}</option>)}
              </select>
              <select
                value={filterLanguage}
                onChange={e => setFilterLanguage(e.target.value)}
                className="text-sm border border-slate-300 rounded-lg px-3 py-2 focus:outline-none focus:ring-2 focus:ring-blue-500 bg-white sm:max-w-40"
              >
                <option value="">{t('meetings.allLanguages')}</option>
                {languageOptions.map(language => <option key={language} value={language}>{language.toUpperCase()}</option>)}
              </select>
              {(filterSpeaker || filterType || filterLanguage || search) && (
                <button
                  onClick={clearFilters}
                  className="text-sm text-slate-500 hover:text-slate-700 px-3 py-2 border border-slate-300 rounded-lg hover:bg-slate-50"
                >
                  {t('common.clear')}
                </button>
              )}
            </div>

            <p className="text-xs text-slate-400 mb-3">{t('meetings.count', { shown: filtered.length, total: meetings.length })}</p>

            {filtered.length === 0 ? (
              <div className="text-center py-16 text-slate-400 text-sm">{t('meetings.empty')}</div>
            ) : (
              <div className="grid gap-3 sm:grid-cols-2 xl:grid-cols-3">
                {filtered.map(meeting => (
                  <button
                    key={meeting.id}
                    onClick={() => setSelected(meeting)}
                    className="text-start bg-white border border-slate-200 rounded-xl p-4 shadow-sm hover:border-blue-400 hover:shadow-md transition-all group"
                  >
                    <div className="flex items-center gap-2 flex-wrap mb-2">
                      <TypeBadge type={meeting.meeting_type} />
                      <span className="text-xs bg-slate-100 text-slate-400 px-2 py-0.5 rounded-full ms-auto">{meeting.language.toUpperCase()}</span>
                    </div>

                    <p className="text-sm font-medium text-slate-800 line-clamp-2 group-hover:text-blue-700 transition-colors">
                      {meeting.meeting_title}
                    </p>

                    {meeting.gold_summary && (
                      <p className="text-xs text-slate-500 mt-2 line-clamp-3 leading-relaxed">
                        {meeting.gold_summary}
                      </p>
                    )}

                    <div className="flex flex-wrap gap-1 mt-2">
                      {(meeting.speakers ?? []).slice(0, 3).map(speaker => (
                        <span key={speakerLabel(speaker, speakerDesignations)} className="text-xs bg-blue-50 text-blue-600 px-1.5 py-0.5 rounded">{speakerLabel(speaker, speakerDesignations)}</span>
                      ))}
                      {(meeting.speakers ?? []).length > 3 && (
                        <span className="text-xs text-slate-400">+{meeting.speakers.length - 3}</span>
                      )}
                    </div>

                    <div className="flex items-center gap-2 mt-3 pt-3 border-t border-slate-100 text-xs text-slate-400">
                      <span>{meeting.duration_minutes} min</span>
                      <span>{meeting.gold_action_items?.length ?? 0} {t('meetings.actions')}</span>
                      <span>{meeting.gold_decisions?.length ?? 0} {t('meetings.decisions')}</span>
                      <span className="ms-auto text-blue-400 group-hover:text-blue-600">{t('common.viewDetails')} -&gt;</span>
                    </div>
                  </button>
                ))}
              </div>
            )}
          </>
        )}
      </div>

      {selected && <MeetingDrawer meeting={selected} speakerDesignations={speakerDesignations} onClose={() => setSelected(null)} />}
    </div>
  )
}
