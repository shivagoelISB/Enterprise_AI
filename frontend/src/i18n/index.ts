import i18n from 'i18next'
import { initReactI18next } from 'react-i18next'
import en from './locales/en.json'
import ar from './locales/ar.json'

export const LANGUAGE_STORAGE_KEY = 'enterprise_ai_language'
export const SUPPORTED_LANGUAGES = ['en', 'ar'] as const
export type SupportedLanguage = (typeof SUPPORTED_LANGUAGES)[number]

function storedLanguage(): SupportedLanguage {
  const value = window.localStorage.getItem(LANGUAGE_STORAGE_KEY)
  return value === 'ar' ? 'ar' : 'en'
}

i18n
  .use(initReactI18next)
  .init({
    resources: {
      en: { translation: en },
      ar: { translation: ar },
    },
    lng: storedLanguage(),
    fallbackLng: 'en',
    interpolation: {
      escapeValue: false,
    },
  })

export function syncDocumentLanguage(language: string) {
  const lang: SupportedLanguage = language === 'ar' ? 'ar' : 'en'
  document.documentElement.lang = lang
  document.documentElement.dir = lang === 'ar' ? 'rtl' : 'ltr'
  window.localStorage.setItem(LANGUAGE_STORAGE_KEY, lang)
}

syncDocumentLanguage(i18n.language)
i18n.on('languageChanged', syncDocumentLanguage)

export default i18n
