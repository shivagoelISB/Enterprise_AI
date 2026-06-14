import { useTranslation } from 'react-i18next'
import { Message } from '../types'
import SourceCard from './SourceCard'

interface Props {
  message: Message
  showSources: boolean
}

function isArabic(text: string): boolean {
  const arabicChars = [...text].filter(ch => ch >= '\u0600' && ch <= '\u06ff').length
  return arabicChars / Math.max(text.length, 1) > 0.3
}

export default function ChatMessage({ message, showSources }: Props) {
  const { t } = useTranslation()
  const isUser = message.role === 'user'
  const arabic = isArabic(message.content)
  const dir = arabic ? 'rtl' : 'ltr'
  const isLineageMode = message.searchMode === 'lineage'
  const lineage = [...(message.lineage ?? [])].sort(
    (left, right) => (right.composite_relationship_score ?? 0) - (left.composite_relationship_score ?? 0),
  )

  if (isUser) {
    return (
      <div className="flex justify-end mb-4">
        <div
          dir={dir}
          className="max-w-[75%] bg-blue-600 text-white px-4 py-3 rounded-2xl rounded-br-sm text-sm leading-relaxed shadow-sm"
          style={{ fontFamily: arabic ? "'IBM Plex Sans Arabic', 'Noto Sans Arabic', sans-serif" : 'inherit' }}
        >
          {message.content}
        </div>
      </div>
    )
  }

  return (
    <div className="flex justify-start mb-4">
      <div className="max-w-[80%]">
        <div className="flex items-center gap-2 mb-1">
          <div className="w-7 h-7 rounded-full bg-gradient-to-br from-blue-500 to-indigo-600 flex items-center justify-center text-white text-xs font-bold">
            AI
          </div>
          {message.model && (
            <span className="text-xs text-slate-400 bg-slate-100 px-2 py-0.5 rounded-full">
              {message.model}
            </span>
          )}
        </div>
        <div
          dir={dir}
          className="bg-white border border-slate-200 px-4 py-3 rounded-2xl rounded-tl-sm text-sm leading-relaxed text-slate-800 shadow-sm"
          style={{ fontFamily: arabic ? "'IBM Plex Sans Arabic', 'Noto Sans Arabic', sans-serif" : 'inherit' }}
        >
          {message.loading ? (
            <span className="flex gap-1">
              <span className="w-2 h-2 bg-blue-400 rounded-full animate-bounce" style={{ animationDelay: '0ms' }} />
              <span className="w-2 h-2 bg-blue-400 rounded-full animate-bounce" style={{ animationDelay: '150ms' }} />
              <span className="w-2 h-2 bg-blue-400 rounded-full animate-bounce" style={{ animationDelay: '300ms' }} />
            </span>
          ) : (
            <span className="whitespace-pre-wrap">{message.content}</span>
          )}
        </div>
        {!message.loading && !isLineageMode && showSources && message.sources && message.sources.length > 0 && (
          <div className="mt-1 px-1">
            <SourceCard sources={message.sources} />
          </div>
        )}
        {!message.loading && lineage.length > 0 && (
          <div className="mt-2 px-1 space-y-2">
            <p className="text-xs font-semibold text-slate-500 uppercase tracking-wide">{t('chat.documentLineage')}</p>
            {lineage.slice(0, 6).map((edge, index) => (
              <div key={`${edge.source_asset_id}-${edge.target_asset_id}-${edge.relationship_type}-${index}`} className="bg-white border border-slate-200 rounded-lg p-3 shadow-sm">
                <div className="space-y-1 text-xs">
                  <div className="font-medium text-slate-700 break-words">{edge.source_title}</div>
                  <div>
                    <span className="inline-flex rounded bg-blue-50 text-blue-700 px-2 py-0.5">
                      {edge.relationship_type.replace(/_/g, ' ')}
                    </span>
                  </div>
                  <div className="font-medium text-slate-700 break-words">{edge.target_title}</div>
                </div>
                <div className="mt-2 grid grid-cols-2 sm:grid-cols-5 gap-2 text-[11px] text-slate-500">
                  <Score label={t('chat.composite')} value={edge.composite_relationship_score} />
                  <Score label={t('chat.confidence')} value={edge.evidence_confidence_score} />
                  <Score label={t('chat.semantic')} value={edge.semantic_similarity_score} />
                  <Score label={t('chat.weight')} value={edge.relationship_type_weight} />
                  <Score label={t('chat.context')} value={edge.context_match_score} />
                </div>
                {edge.evidence_text && (
                  <p className="mt-2 text-xs text-slate-500">{edge.evidence_text}</p>
                )}
              </div>
            ))}
          </div>
        )}
      </div>
    </div>
  )
}

function Score({ label, value }: { label: string; value: number | null }) {
  return (
    <div>
      <span className="block text-slate-400">{label}</span>
      <span className="font-medium text-slate-700">{value == null ? '-' : value.toFixed(3)}</span>
    </div>
  )
}
