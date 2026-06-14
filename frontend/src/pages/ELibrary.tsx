import { useState, useEffect, useMemo } from 'react'
import { useTranslation } from 'react-i18next'
import { Document, DocumentRetention, DuplicateMatch } from '../types'
import {
  fetchDocuments,
  fetchDocumentDuplicates,
  fetchDocumentRetention,
  fetchExpiringDocuments,
  translateText,
} from '../api/client'

// ── Colour helpers ─────────────────────────────────────────────────────────

const DOC_TYPE_STYLES: Record<string, string> = {
  policy:      'bg-purple-100 text-purple-700',
  report:      'bg-blue-100 text-blue-700',
  contract:    'bg-amber-100 text-amber-700',
  memo:        'bg-green-100 text-green-700',
  spreadsheet: 'bg-teal-100 text-teal-700',
  slides:      'bg-pink-100 text-pink-700',
  other:       'bg-slate-100 text-slate-600',
}

const SENSITIVITY_STYLES: Record<string, string> = {
  public:       'bg-green-100 text-green-700',
  internal:     'bg-slate-100 text-slate-600',
  confidential: 'bg-yellow-100 text-yellow-700',
  restricted:   'bg-red-100 text-red-700',
}

const SENSITIVITY_ICONS: Record<string, string> = {
  public: '🌐', internal: '🏢', confidential: '🔒', restricted: '🔴',
}

function DocTypeBadge({ type }: { type: string | null }) {
  if (!type) return null
  return (
    <span className={`text-xs font-medium px-2 py-0.5 rounded-full capitalize ${DOC_TYPE_STYLES[type] ?? DOC_TYPE_STYLES.other}`}>
      {type}
    </span>
  )
}

function SensitivityBadge({ level }: { level: string | null }) {
  if (!level) return null
  return (
    <span className={`text-xs font-medium px-2 py-0.5 rounded-full capitalize flex items-center gap-1 ${SENSITIVITY_STYLES[level] ?? SENSITIVITY_STYLES.internal}`}>
      {SENSITIVITY_ICONS[level]} {level}
    </span>
  )
}

// ── Stats bar ──────────────────────────────────────────────────────────────

function StatsBar({ docs, expiring }: { docs: Document[]; expiring: DocumentRetention[] }) {
  const { t } = useTranslation()
  const counts = useMemo(() => {
    const byType: Record<string, number> = {}
    const bySens: Record<string, number> = {}
    for (const d of docs) {
      if (d.doc_type) byType[d.doc_type] = (byType[d.doc_type] ?? 0) + 1
      if (d.sensitivity_level) bySens[d.sensitivity_level] = (bySens[d.sensitivity_level] ?? 0) + 1
    }
    return { byType, bySens }
  }, [docs])

  return (
    <div className="grid grid-cols-2 sm:grid-cols-4 gap-3 mb-6">
      <div className="bg-white rounded-xl p-4 border border-slate-200 shadow-sm">
        <p className="text-2xl font-bold text-slate-800">{docs.length}</p>
        <p className="text-xs text-slate-500 mt-0.5">{t('elibrary.totalDocuments')}</p>
      </div>
      <div className="bg-white rounded-xl p-4 border border-slate-200 shadow-sm">
        <p className="text-2xl font-bold text-blue-600">{Object.keys(counts.byType).length}</p>
        <p className="text-xs text-slate-500 mt-0.5">{t('elibrary.documentTypes')}</p>
        <p className="text-xs text-slate-400 mt-1 truncate">
          {Object.entries(counts.byType).sort((a,b)=>b[1]-a[1]).slice(0,3).map(([t,n])=>`${t}(${n})`).join(' · ')}
        </p>
      </div>
      <div className="bg-white rounded-xl p-4 border border-slate-200 shadow-sm">
        <p className="text-2xl font-bold text-red-500">{(counts.bySens.restricted ?? 0) + (counts.bySens.confidential ?? 0)}</p>
        <p className="text-xs text-slate-500 mt-0.5">{t('elibrary.sensitiveDocs')}</p>
        <p className="text-xs text-slate-400 mt-1">{t('elibrary.confidentialRestricted')}</p>
      </div>
      <div className="bg-white rounded-xl p-4 border border-slate-200 shadow-sm">
        <p className="text-2xl font-bold text-amber-500">{expiring.length}</p>
        <p className="text-xs text-slate-500 mt-0.5">{t('elibrary.expiring')}</p>
        <p className="text-xs text-slate-400 mt-1">{t('elibrary.retentionNeeded')}</p>
      </div>
    </div>
  )
}

// ── Document detail drawer ─────────────────────────────────────────────────

function DocumentDrawer({
  doc,
  onClose,
}: {
  doc: Document
  onClose: () => void
}) {
  const { t } = useTranslation()
  const [retention, setRetention] = useState<DocumentRetention | null | undefined>(undefined)
  const [duplicates, setDuplicates] = useState<DuplicateMatch[] | null>(null)
  const [dupLoading, setDupLoading] = useState(false)
  const [translatedSummary, setTranslatedSummary] = useState<string | null>(null)
  const [translating, setTranslating] = useState(false)
  const [translateError, setTranslateError] = useState<string | null>(null)
  const [showTranslated, setShowTranslated] = useState(false)

  // Detect doc language and derive the target for translation
  const docLang = (doc.language ?? '').toLowerCase()
  const targetLang: 'arabic' | 'english' = docLang === 'ar' ? 'english' : 'arabic'
  const targetLabel = targetLang === 'arabic' ? 'العربية' : 'English'

  useEffect(() => {
    fetchDocumentRetention(doc.doc_id).then(setRetention).catch(() => setRetention(null))
    // Reset translation state when a different doc is opened
    setTranslatedSummary(null)
    setShowTranslated(false)
    setTranslateError(null)
  }, [doc.doc_id])

  const checkDuplicates = async () => {
    setDupLoading(true)
    try {
      const result = await fetchDocumentDuplicates(doc.doc_id)
      setDuplicates(result)
    } catch {
      setDuplicates([])
    } finally {
      setDupLoading(false)
    }
  }

  const handleTranslate = async () => {
    if (showTranslated) { setShowTranslated(false); return }
    if (translatedSummary) { setShowTranslated(true); return }
    if (!doc.brief_summary) return
    setTranslating(true)
    setTranslateError(null)
    try {
      const result = await translateText(doc.brief_summary, targetLang)
      setTranslatedSummary(result)
      setShowTranslated(true)
    } catch {
      setTranslateError('Translation failed. Please try again.')
    } finally {
      setTranslating(false)
    }
  }

  const displaySummary = showTranslated && translatedSummary ? translatedSummary : doc.brief_summary

  return (
    <div className="fixed inset-0 z-50 flex justify-end rtl:justify-start" onClick={onClose}>
      <div
        className="w-full max-w-lg bg-white h-full shadow-2xl overflow-y-auto flex flex-col"
        onClick={e => e.stopPropagation()}
      >
        {/* Header */}
        <div className="sticky top-0 bg-white border-b border-slate-200 px-6 py-4 flex items-start justify-between gap-3">
          <div className="flex-1 min-w-0">
            <p className="font-semibold text-slate-800 text-sm leading-snug break-words">{doc.title}</p>
            <div className="flex items-center gap-2 mt-2 flex-wrap">
              <DocTypeBadge type={doc.doc_type} />
              <SensitivityBadge level={doc.sensitivity_level} />
              {doc.language && (
                <span className="text-xs bg-slate-100 text-slate-500 px-2 py-0.5 rounded-full">{doc.language.toUpperCase()}</span>
              )}
            </div>
            {/* Translate button — only if there is a summary to translate */}
            {doc.brief_summary && (
              <button
                onClick={handleTranslate}
                disabled={translating}
                className={`mt-3 inline-flex items-center gap-1.5 text-xs px-3 py-1.5 rounded-full border transition-colors disabled:opacity-50 ${
                  showTranslated
                    ? 'bg-indigo-50 border-indigo-300 text-indigo-700 hover:bg-indigo-100'
                    : 'bg-slate-50 border-slate-300 text-slate-600 hover:bg-slate-100'
                }`}
              >
                <svg className="w-3.5 h-3.5" fill="none" viewBox="0 0 24 24" stroke="currentColor" strokeWidth={2}>
                  <path strokeLinecap="round" strokeLinejoin="round" d="M3 5h12M9 3v2m1.048 9.5A18.022 18.022 0 016.412 9m6.088 9h7M11 21l5-10 5 10M12.751 5C11.783 10.77 8.07 15.61 3 18.129" />
                </svg>
                {translating
                  ? 'Translating…'
                  : showTranslated
                    ? `Show original`
                    : `Translate to ${targetLabel}`}
              </button>
            )}
            {translateError && (
              <p className="mt-1.5 text-xs text-red-500">{translateError}</p>
            )}
          </div>
          <button onClick={onClose} className="text-slate-400 hover:text-slate-700 text-xl leading-none mt-0.5" aria-label={t('common.clear')}>✕</button>
        </div>

        <div className="p-6 space-y-6">
          {/* Summary */}
          {displaySummary && (
            <section>
              <h3 className="text-xs font-semibold text-slate-500 uppercase tracking-wide mb-2 flex items-center gap-2">
                {t('common.summary')}
                {showTranslated && (
                  <span className="text-[10px] font-normal bg-indigo-100 text-indigo-600 px-1.5 py-0.5 rounded-full normal-case">
                    {targetLabel} translation
                  </span>
                )}
              </h3>
              <p
                className="text-sm text-slate-700 leading-relaxed"
                dir={showTranslated && targetLang === 'arabic' ? 'rtl' : 'ltr'}
              >
                {displaySummary}
              </p>
            </section>
          )}

          {/* Keywords */}
          {doc.keywords?.length > 0 && (
            <section>
              <h3 className="text-xs font-semibold text-slate-500 uppercase tracking-wide mb-2">{t('common.keywords')}</h3>
              <div className="flex flex-wrap gap-1.5">
                {doc.keywords.map(k => (
                  <span key={k} className="text-xs bg-blue-50 text-blue-700 border border-blue-200 px-2 py-0.5 rounded-full">{k}</span>
                ))}
              </div>
            </section>
          )}

          {/* Entities */}
          {doc.entities?.length > 0 && (
            <section>
              <h3 className="text-xs font-semibold text-slate-500 uppercase tracking-wide mb-2">{t('common.entities')}</h3>
              <div className="flex flex-wrap gap-1.5">
                {doc.entities.map(e => (
                  <span key={e} className="text-xs bg-slate-50 text-slate-600 border border-slate-200 px-2 py-0.5 rounded-full">{e}</span>
                ))}
              </div>
            </section>
          )}

          {/* Retention */}
          <section>
            <h3 className="text-xs font-semibold text-slate-500 uppercase tracking-wide mb-2">{t('elibrary.retentionPolicy')}</h3>
            {retention === undefined && <p className="text-xs text-slate-400">{t('common.loading')}</p>}
            {retention === null && <p className="text-xs text-slate-400">{t('elibrary.noRetention')}</p>}
            {retention && (
              <div className="bg-slate-50 rounded-lg p-3 space-y-1 text-xs text-slate-700">
                <div className="flex justify-between">
                  <span className="text-slate-500">{t('elibrary.policy')}</span>
                  <span className="font-medium capitalize">{retention.policy_name.replace(/_/g, ' ')}</span>
                </div>
                <div className="flex justify-between">
                  <span className="text-slate-500">{t('elibrary.retention')}</span>
                  <span>{retention.retention_days === 0 ? t('elibrary.permanent') : t('elibrary.days', { count: retention.retention_days })}</span>
                </div>
                <div className="flex justify-between">
                  <span className="text-slate-500">{t('elibrary.applied')}</span>
                  <span>{new Date(retention.applied_at).toLocaleDateString()}</span>
                </div>
                {retention.expiry_date && (
                  <div className="flex justify-between">
                    <span className="text-slate-500">{t('elibrary.expires')}</span>
                    <span className={new Date(retention.expiry_date) < new Date(Date.now() + 365*24*60*60*1000) ? 'text-amber-600 font-medium' : ''}>
                      {new Date(retention.expiry_date).toLocaleDateString()}
                    </span>
                  </div>
                )}
              </div>
            )}
          </section>

          {/* File info */}
          <section>
            <h3 className="text-xs font-semibold text-slate-500 uppercase tracking-wide mb-2">{t('elibrary.fileInfo')}</h3>
            <div className="bg-slate-50 rounded-lg p-3 space-y-1 text-xs text-slate-700">
              <div className="flex justify-between">
                <span className="text-slate-500">{t('common.storageKey')}</span>
                <span className="font-mono text-slate-600 truncate max-w-48">{doc.minio_key}</span>
              </div>
              {doc.file_size_bytes && (
                <div className="flex justify-between">
                  <span className="text-slate-500">{t('common.size')}</span>
                  <span>{(doc.file_size_bytes / 1024 / 1024).toFixed(2)} MB</span>
                </div>
              )}
              {doc.mime_type && (
                <div className="flex justify-between">
                  <span className="text-slate-500">{t('common.type')}</span>
                  <span>{doc.mime_type}</span>
                </div>
              )}
            </div>
          </section>

          {/* Duplicate detection */}
          <section>
            <h3 className="text-xs font-semibold text-slate-500 uppercase tracking-wide mb-2">{t('elibrary.duplicateDetection')}</h3>
            {duplicates === null ? (
              <button
                onClick={checkDuplicates}
                disabled={dupLoading}
                className="w-full text-sm border border-slate-300 hover:border-blue-400 hover:bg-blue-50 text-slate-600 hover:text-blue-700 rounded-lg py-2 transition-colors disabled:opacity-50"
              >
                {dupLoading ? t('elibrary.checking') : t('elibrary.runDuplicateCheck')}
              </button>
            ) : duplicates.length === 0 ? (
              <p className="text-xs text-green-600 flex items-center gap-1.5">
                <span>✓</span> {t('elibrary.noDuplicates')}
              </p>
            ) : (
              <div className="space-y-2">
                {duplicates.map(d => (
                  <div key={d.doc_id} className="bg-amber-50 border border-amber-200 rounded-lg p-3 text-xs">
                    <p className="font-medium text-amber-800 truncate">{d.title}</p>
                    <div className="flex gap-3 mt-1 text-amber-600">
                      <span className="capitalize">{d.match_type.replace('_', ' ')}</span>
                      <span>·</span>
                      <span>{t('elibrary.similarity', { value: (d.similarity * 100).toFixed(1) })}</span>
                    </div>
                  </div>
                ))}
              </div>
            )}
          </section>
        </div>
      </div>
    </div>
  )
}

// ── Main E-Library page ────────────────────────────────────────────────────

const ROLE_LABELS: Record<string, string> = {
  executive: 'Executive', analyst: 'Analyst', compliance: 'Compliance',
  it_admin: 'IT Admin', general: 'General',
}

const DOC_TYPES = ['policy', 'report', 'contract', 'memo', 'spreadsheet', 'slides', 'other']
const SENSITIVITY_LEVELS = ['public', 'internal', 'confidential', 'restricted']

const ROLE_ALLOWED_LEVELS: Record<string, string[]> = {
  executive:  ['public', 'internal', 'confidential', 'restricted'],
  compliance: ['public', 'internal', 'confidential'],
  analyst:    ['public', 'internal', 'confidential'],
  it_admin:   ['public', 'internal', 'confidential'],
  general:    ['public', 'internal'],
}

export default function ELibrary({ role }: { role?: string | null }) {
  const { t } = useTranslation()
  const [docs, setDocs] = useState<Document[]>([])
  const [expiring, setExpiring] = useState<DocumentRetention[]>([])
  const [loading, setLoading] = useState(true)
  const [search, setSearch] = useState('')
  const [filterType, setFilterType] = useState('')
  const [filterSens, setFilterSens] = useState('')
  const [selected, setSelected] = useState<Document | null>(null)

  const allowedLevels = ROLE_ALLOWED_LEVELS[role ?? ''] ?? ['public', 'internal']
  const isFilterBlocked = filterSens !== '' && !allowedLevels.includes(filterSens)

  useEffect(() => {
    setLoading(true)
    Promise.all([
      fetchDocuments(),
      fetchExpiringDocuments(365),
    ]).then(([d, e]) => {
      setDocs(d)
      setExpiring(e)
    }).catch(console.error).finally(() => setLoading(false))
  }, [])

  const filtered = useMemo(() => {
    const q = search.toLowerCase()
    return docs.filter(d => {
      if (filterType && d.doc_type !== filterType) return false
      if (filterSens && d.sensitivity_level !== filterSens) return false
      if (q && !d.title.toLowerCase().includes(q) &&
          !d.brief_summary?.toLowerCase().includes(q) &&
          !d.keywords?.some(k => k.toLowerCase().includes(q)) &&
          !d.entities?.some(e => e.toLowerCase().includes(q))) return false
      return true
    })
  }, [docs, search, filterType, filterSens])

  return (
    <div className="flex-1 overflow-y-auto bg-slate-50">
      {/* Page header */}
      <div className="bg-white border-b border-slate-200 px-6 py-5">
        <h1 className="text-xl font-semibold text-slate-800">{t('elibrary.title')}</h1>
        <p className="text-sm text-slate-500 mt-0.5">{t('elibrary.subtitle')}</p>
      </div>

      <div className="p-6">
        {loading ? (
          <div className="flex items-center justify-center h-64 text-slate-400 text-sm">{t('elibrary.loading')}</div>
        ) : (
          <>
            <StatsBar docs={docs} expiring={expiring} />

            {/* Filters */}
            <div className="flex flex-col sm:flex-row gap-3 mb-5">
              <div className="relative flex-1">
                <svg className="absolute start-3 top-1/2 -translate-y-1/2 w-4 h-4 text-slate-400" fill="none" stroke="currentColor" viewBox="0 0 24 24">
                  <path strokeLinecap="round" strokeLinejoin="round" strokeWidth={2} d="M21 21l-4.35-4.35M17 11A6 6 0 1 1 5 11a6 6 0 0 1 12 0z" />
                </svg>
                <input
                  type="text"
                  placeholder={t('elibrary.searchPlaceholder')}
                  value={search}
                  onChange={e => setSearch(e.target.value)}
                  className="w-full ps-9 pe-4 py-2 text-sm border border-slate-300 rounded-lg focus:outline-none focus:ring-2 focus:ring-blue-500"
                />
              </div>
              <select
                value={filterType}
                onChange={e => setFilterType(e.target.value)}
                className="text-sm border border-slate-300 rounded-lg px-3 py-2 focus:outline-none focus:ring-2 focus:ring-blue-500 bg-white"
              >
                <option value="">{t('elibrary.allTypes')}</option>
                {DOC_TYPES.map(t => <option key={t} value={t} className="capitalize">{t}</option>)}
              </select>
              <select
                value={filterSens}
                onChange={e => setFilterSens(e.target.value)}
                className="text-sm border border-slate-300 rounded-lg px-3 py-2 focus:outline-none focus:ring-2 focus:ring-blue-500 bg-white"
              >
                <option value="">{t('elibrary.allSensitivity')}</option>
                {SENSITIVITY_LEVELS.map(s => <option key={s} value={s} className="capitalize">{s}</option>)}
              </select>
              {(filterType || filterSens || search) && (
                <button
                  onClick={() => { setSearch(''); setFilterType(''); setFilterSens('') }}
                  className="text-sm text-slate-500 hover:text-slate-700 px-3 py-2 border border-slate-300 rounded-lg hover:bg-slate-50"
                >
                  {t('common.clear')}
                </button>
              )}
            </div>

            <p className="text-xs text-slate-400 mb-3">{t('elibrary.count', { shown: filtered.length, total: docs.length })}</p>

            {/* Document grid */}
            {filtered.length === 0 ? (
              isFilterBlocked ? (
                <div className="flex flex-col items-center py-16 gap-3">
                  <span className="text-4xl">🔒</span>
                  <p className="text-slate-700 font-medium text-sm">
                    You are not authorised to view <span className="capitalize font-semibold">{filterSens}</span> documents.
                  </p>
                  <p className="text-slate-400 text-xs">
                    Your role (<span className="font-medium capitalize">{ROLE_LABELS[role ?? ''] ?? role ?? 'unknown'}</span>) only permits access to:{' '}
                    <span className="font-medium">{allowedLevels.join(', ')}</span>.
                  </p>
                </div>
              ) : (
                <div className="text-center py-16 text-slate-400 text-sm">{t('elibrary.empty')}</div>
              )
            ) : (
              <div className="grid gap-3 sm:grid-cols-2 xl:grid-cols-3">
                {filtered.map(doc => (
                  <button
                    key={doc.doc_id}
                    onClick={() => setSelected(doc)}
                    className="text-start bg-white border border-slate-200 rounded-xl p-4 shadow-sm hover:border-blue-400 hover:shadow-md transition-all group"
                  >
                    {/* Top row: badges */}
                    <div className="flex items-center gap-2 flex-wrap mb-2">
                      <DocTypeBadge type={doc.doc_type} />
                      <SensitivityBadge level={doc.sensitivity_level} />
                      {doc.language && (
                        <span className="text-xs bg-slate-100 text-slate-400 px-2 py-0.5 rounded-full ms-auto">{doc.language.toUpperCase()}</span>
                      )}
                    </div>

                    {/* Title */}
                    <p className="text-sm font-medium text-slate-800 line-clamp-2 group-hover:text-blue-700 transition-colors">
                      {doc.title}
                    </p>

                    {/* Summary */}
                    {doc.brief_summary && (
                      <p className="text-xs text-slate-500 mt-2 line-clamp-2 leading-relaxed">
                        {doc.brief_summary}
                      </p>
                    )}

                    {/* Keywords */}
                    {doc.keywords?.length > 0 && (
                      <div className="flex flex-wrap gap-1 mt-2">
                        {doc.keywords.slice(0, 4).map(k => (
                          <span key={k} className="text-xs bg-blue-50 text-blue-600 px-1.5 py-0.5 rounded">{k}</span>
                        ))}
                        {doc.keywords.length > 4 && (
                          <span className="text-xs text-slate-400">+{doc.keywords.length - 4}</span>
                        )}
                      </div>
                    )}

                    {/* Footer */}
                    <div className="flex items-center gap-2 mt-3 pt-3 border-t border-slate-100 text-xs text-slate-400">
                      {doc.file_size_bytes && (
                        <span>{(doc.file_size_bytes / 1024 / 1024).toFixed(1)} MB</span>
                      )}
                      {doc.mime_type?.includes('pdf') && <span>PDF</span>}
                      {doc.mime_type?.includes('sheet') && <span>Excel</span>}
                      <span className="ms-auto text-blue-400 group-hover:text-blue-600">{t('common.viewDetails')} →</span>
                    </div>
                  </button>
                ))}
              </div>
            )}
          </>
        )}
      </div>

      {selected && <DocumentDrawer doc={selected} onClose={() => setSelected(null)} />}
    </div>
  )
}
