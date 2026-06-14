import { useTranslation } from 'react-i18next'
import { SourceCitation } from '../types'

interface Props {
  sources: SourceCitation[]
}

export default function SourceCard({ sources }: Props) {
  const { t } = useTranslation()
  if (!sources.length) return null

  return (
    <div className="mt-3 space-y-2">
      <p className="text-xs font-semibold text-slate-500 uppercase tracking-wide">
        {t('common.sources')} · {sources.length} {t('common.chunks')}
      </p>
      {sources.map((src, i) => {
        const isMeeting = src.source_type === 'meeting'
        const docName = isMeeting
          ? `${t('common.meetings')} ${src.meeting_id ?? src.doc_id}`
          : src.doc_id.split('/').pop() ?? src.doc_id
        const isOcr = src.source === 'ocr'
        const timing = src.start_time_ms != null && src.end_time_ms != null
          ? [
              Math.floor(src.start_time_ms / 60000),
              String(Math.floor((src.start_time_ms % 60000) / 1000)).padStart(2, '0'),
            ].join(':')
          : null
        return (
          <div
            key={i}
            className={`border-s-2 ps-3 py-1 rounded-e-md ${
              isMeeting ? 'border-teal-400 bg-teal-50' : 'border-blue-400 bg-blue-50'
            }`}
          >
            <div className="flex items-center gap-2 text-xs text-slate-600 font-medium">
              <span>{docName}</span>
              <span className="text-slate-400">·</span>
              <span>{isMeeting ? (timing ? `${t('common.at')} ${timing}` : t('common.transcript')) : `${t('common.page')} ${src.page_num}`}</span>
              <span className="text-slate-400">·</span>
              <span className={isMeeting ? 'text-teal-700' : isOcr ? 'text-amber-600' : 'text-green-600'}>
                {isMeeting ? t('common.transcript') : isOcr ? 'OCR' : t('common.text')}
              </span>
              {isMeeting && src.speaker_label && (
                <>
                  <span className="text-slate-400">·</span>
                  <span className="text-slate-500">{src.speaker_label}</span>
                </>
              )}
              <span className="ms-auto text-slate-400">
                {(src.combined_score * 100).toFixed(0)}% {t('common.match')}
              </span>
            </div>
            <p className="text-xs text-slate-500 mt-1 italic line-clamp-2">
              "{src.excerpt}"
            </p>
          </div>
        )
      })}
    </div>
  )
}
