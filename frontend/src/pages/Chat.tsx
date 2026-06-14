import { useState, useRef, useEffect, useCallback } from 'react'
import { useTranslation } from 'react-i18next'
import { Message } from '../types'
import ChatMessage from '../components/ChatMessage'
import LanguageSwitcher from '../components/LanguageSwitcher'
import { queryRagStream, fetchAvailableModels } from '../api/client'

function generateId() {
  return Math.random().toString(36).slice(2)
}

const SESSION_ID = generateId()
type SearchMode = 'hybrid' | 'lineage'

export default function Chat({ role }: { role?: string | null }) {
  const { t, i18n } = useTranslation()
  const [messages, setMessages] = useState<Message[]>([])
  const [input, setInput] = useState('')
  const [loading, setLoading] = useState(false)
  const [topK, setTopK] = useState(5)
  const [searchMode, setSearchMode] = useState<SearchMode>('hybrid')
  const [showSources, setShowSources] = useState(true)
  const [conversationId, setConversationId] = useState(generateId)
  const [availableModels, setAvailableModels] = useState<string[]>([])
  const [model, setModel] = useState<string | null>(null)
  const bottomRef = useRef<HTMLDivElement>(null)
  const inputRef = useRef<HTMLTextAreaElement>(null)

  useEffect(() => {
    bottomRef.current?.scrollIntoView({ behavior: 'smooth' })
  }, [messages])

  useEffect(() => {
    fetchAvailableModels()
      .then(({ models, default: def }) => {
        setAvailableModels(models)
        setModel(def)
      })
      .catch(() => { /* leave empty - dropdown will show "Server default" only */ })
  }, [])

  const sendMessage = useCallback(async () => {
    const question = input.trim()
    if (!question || loading) return

    const userMsg: Message = { id: generateId(), role: 'user', content: question }
    const assistantId = generateId()
    const assistantMsg: Message = { id: assistantId, role: 'assistant', content: '', loading: true, searchMode }

    setMessages(prev => [...prev, userMsg, assistantMsg])
    setInput('')
    setLoading(true)

    try {
      let answer = ''
      for await (const event of queryRagStream(question, topK, role, SESSION_ID, conversationId, model, searchMode)) {
        if (event.type === 'sources') {
          setMessages(prev =>
            prev.map(m => m.id === assistantId ? { ...m, sources: event.content as any } : m)
          )
        } else if (event.type === 'lineage') {
          setMessages(prev =>
            prev.map(m => m.id === assistantId ? { ...m, lineage: event.content as any } : m)
          )
        } else if (event.type === 'token') {
          answer += event.content ?? ''
          setMessages(prev =>
            prev.map(m => m.id === assistantId ? { ...m, content: answer, loading: false } : m)
          )
        } else if (event.type === 'done') {
          break
        } else if (event.type === 'error') {
          setMessages(prev =>
            prev.map(m => m.id === assistantId ? { ...m, content: t('chat.errorPrefix', { message: event.content }), loading: false } : m)
          )
        }
      }
    } catch {
      setMessages(prev =>
        prev.map(m =>
          m.id === assistantId
            ? { ...m, content: t('chat.apiError'), loading: false }
            : m
        )
      )
    } finally {
      setLoading(false)
    }
  }, [input, loading, topK, role, conversationId, model, searchMode, t])

  const handleKeyDown = (e: React.KeyboardEvent<HTMLTextAreaElement>) => {
    if (e.key === 'Enter' && !e.shiftKey) {
      e.preventDefault()
      sendMessage()
    }
  }

  return (
    <div className="flex flex-1 h-full min-w-0">
      {/* Sidebar */}
      <aside className="w-60 bg-slate-900 text-white flex flex-col shrink-0">
        <div className="p-4 border-b border-slate-700">
          <h1 className="text-base font-semibold tracking-tight">{t('chat.title')}</h1>
          <p className="text-xs text-slate-400 mt-0.5">{t('chat.subtitle')}</p>
          <div className="mt-3">
            <LanguageSwitcher />
          </div>
        </div>

        <div className="p-4 border-t border-slate-700 mt-auto space-y-4">
          <div>
            <label className="text-xs text-slate-400 block mb-1">{t('chat.searchMode')}</label>
            <div className="grid grid-cols-2 gap-1 rounded-lg bg-slate-800 p-1 border border-slate-700">
              {[
                { value: 'hybrid' as const, label: t('chat.hybrid') },
                { value: 'lineage' as const, label: t('chat.lineage') },
              ].map(option => (
                <button
                  key={option.value}
                  type="button"
                  onClick={() => setSearchMode(option.value)}
                  className={`text-xs rounded-md px-2 py-1.5 transition-colors ${
                    searchMode === option.value
                      ? 'bg-blue-600 text-white'
                      : 'text-slate-400 hover:text-white'
                  }`}
                >
                  {option.label}
                </button>
              ))}
            </div>
          </div>
          <div>
            <label className="text-xs text-slate-400 block mb-1">{t('common.model')}</label>
            <select
              value={model ?? ''}
              onChange={e => setModel(e.target.value || null)}
              disabled={availableModels.length === 0}
              className="w-full bg-slate-800 text-white text-xs rounded-lg px-2 py-1.5 border border-slate-600 focus:outline-none focus:ring-1 focus:ring-blue-500 disabled:opacity-60"
            >
              <option value="">{t('chat.serverDefault')}</option>
              {availableModels.map(m => (
                <option key={m} value={m}>{m}</option>
              ))}
            </select>
            {availableModels.length === 0 && (
              <p className="text-[10px] text-slate-500 mt-1">{t('chat.noModels')}</p>
            )}
          </div>
          <div>
            <label className="text-xs text-slate-400 block mb-1">{t('chat.chunksToRetrieve', { count: topK })}</label>
            <input
              type="range" min={1} max={15} value={topK}
              onChange={e => setTopK(Number(e.target.value))}
              className="w-full accent-blue-500"
            />
          </div>
          <div className="flex items-center justify-between">
            <label className="text-xs text-slate-400">{t('chat.showSources')}</label>
            <button
              onClick={() => setShowSources(s => !s)}
              className={`w-10 h-5 rounded-full transition-colors ${showSources ? 'bg-blue-500' : 'bg-slate-600'}`}
            >
              <span
                className="block w-4 h-4 bg-white rounded-full shadow transition-transform mx-0.5"
                style={{ transform: showSources ? `translateX(${i18n.language === 'ar' ? '-' : ''}1.25rem)` : 'translateX(0)' }}
              />
            </button>
          </div>
          <button
            onClick={() => { setMessages([]); setConversationId(generateId()) }}
            className="w-full text-xs text-slate-400 hover:text-white py-1 rounded border border-slate-700 hover:border-slate-500 transition-colors"
          >
            {t('chat.clearChat')}
          </button>
        </div>
      </aside>

      {/* Chat area */}
      <main className="flex-1 flex flex-col min-w-0">
        {/* pe-44 reserves space for the absolute user-badge at top-end (App.tsx),
            so right-aligned user message bubbles never slide under it. */}
        <div className="flex-1 overflow-y-auto px-6 py-4 pe-44">
          {messages.length === 0 && (
            <div className="h-full flex flex-col items-center justify-center text-center">
              <div className="w-16 h-16 bg-gradient-to-br from-blue-500 to-indigo-600 rounded-2xl flex items-center justify-center text-white text-2xl mb-4 shadow-lg">
                🤖
              </div>
              <h2 className="text-xl font-semibold text-slate-700">{t('chat.heroTitle')}</h2>
              <p className="text-slate-400 mt-2 max-w-sm text-sm">
                {t('chat.heroSubtitle')}
              </p>
              <div className="mt-6 grid grid-cols-1 gap-2 w-full max-w-md">
                {[
                  'What are the key highlights of the FSR 2023 report?',
                  'ما هي أبرز نقاط تقرير الاستقرار المالي 2023؟',
                  'What security features are in the 6th series currency?',
                ].map(q => (
                  <button
                    key={q}
                    onClick={() => { setInput(q); inputRef.current?.focus() }}
                    className="text-start text-sm bg-white border border-slate-200 hover:border-blue-400 hover:bg-blue-50 px-4 py-3 rounded-xl transition-colors text-slate-600"
                    dir={q.charCodeAt(0) > 0x0600 ? 'rtl' : 'ltr'}
                  >
                    {q}
                  </button>
                ))}
              </div>
            </div>
          )}
          {messages.map(msg => (
            <ChatMessage key={msg.id} message={msg} showSources={showSources} />
          ))}
          <div ref={bottomRef} />
        </div>

        {/* Input */}
        <div className="border-t border-slate-200 bg-white px-4 py-3">
          <div className="flex items-end gap-3 max-w-4xl mx-auto">
            <textarea
              ref={inputRef}
              value={input}
              onChange={e => setInput(e.target.value)}
              onKeyDown={handleKeyDown}
              placeholder={t('chat.placeholder')}
              rows={1}
              disabled={loading}
              dir={input && [...input].filter(c => c >= '؀' && c <= 'ۿ').length / Math.max(input.length, 1) > 0.3 ? 'rtl' : 'ltr'}
              className="flex-1 resize-none border border-slate-300 rounded-xl px-4 py-2.5 text-sm focus:outline-none focus:ring-2 focus:ring-blue-500 focus:border-transparent disabled:opacity-50 max-h-32"
              style={{ fontFamily: "'Inter', 'IBM Plex Sans Arabic', 'Noto Sans Arabic', sans-serif" }}
            />
            <button
              onClick={sendMessage}
              disabled={!input.trim() || loading}
              className="shrink-0 bg-blue-600 hover:bg-blue-700 disabled:opacity-40 disabled:cursor-not-allowed text-white w-10 h-10 rounded-xl flex items-center justify-center transition-colors"
            >
              {loading ? (
                <svg className="w-4 h-4 animate-spin" fill="none" viewBox="0 0 24 24">
                  <circle className="opacity-25" cx="12" cy="12" r="10" stroke="currentColor" strokeWidth="4"/>
                  <path className="opacity-75" fill="currentColor" d="M4 12a8 8 0 018-8V0C5.373 0 0 5.373 0 12h4z"/>
                </svg>
              ) : (
                <svg className="w-4 h-4" fill="none" stroke="currentColor" viewBox="0 0 24 24">
                  <path strokeLinecap="round" strokeLinejoin="round" strokeWidth={2} d="M12 19l9 2-9-18-9 18 9-2zm0 0v-8" />
                </svg>
              )}
            </button>
          </div>
          <p className="text-center text-xs text-slate-400 mt-2">
            {t('chat.keyboardHint')}
          </p>
        </div>
      </main>
    </div>
  )
}
