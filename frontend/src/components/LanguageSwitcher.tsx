import { useTranslation } from 'react-i18next'

const OPTIONS = [
  { value: 'en', labelKey: 'language.english' },
  { value: 'ar', labelKey: 'language.arabic' },
] as const

export default function LanguageSwitcher() {
  const { i18n, t } = useTranslation()
  const activeLanguage = i18n.language === 'ar' ? 'ar' : 'en'

  return (
    <div
      className="inline-flex rounded-lg border border-slate-200 bg-white p-1 shadow-sm"
      role="group"
      aria-label={t('language.switcher')}
    >
      {OPTIONS.map(option => {
        const active = activeLanguage === option.value
        return (
          <button
            key={option.value}
            type="button"
            onClick={() => i18n.changeLanguage(option.value)}
            className={`px-3 py-1.5 text-xs font-medium rounded-md transition-colors ${
              active
                ? 'bg-slate-900 text-white'
                : 'text-slate-500 hover:text-slate-900 hover:bg-slate-50'
            }`}
            aria-pressed={active}
          >
            {t(option.labelKey)}
          </button>
        )
      })}
    </div>
  )
}
