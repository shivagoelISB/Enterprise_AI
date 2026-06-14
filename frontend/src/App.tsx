import { useState } from 'react'
import { useTranslation } from 'react-i18next'
import LanguageSwitcher from './components/LanguageSwitcher'
import Chat from './pages/Chat'
import ELibrary from './pages/ELibrary'
import Login from './pages/Login'
import MeetingIntelligence from './pages/MeetingIntelligence'
import ModelPerformance from './pages/ModelPerformance'

type View = 'chat' | 'elibrary' | 'meetings' | 'performance'

const ROLE_LABELS: Record<string, string> = {
  executive:  'Executive',
  analyst:    'Analyst',
  compliance: 'Compliance',
  it_admin:   'IT Admin',
  general:    'General',
}

export default function App() {
  const [view, setView] = useState<View>('chat')
  const [token, setToken]       = useState<string | null>(() => localStorage.getItem('auth_token'))
  const [username, setUsername] = useState<string | null>(() => localStorage.getItem('auth_username'))
  const [role, setRole]         = useState<string | null>(() => localStorage.getItem('auth_role'))
  const { t } = useTranslation()

  function handleLogin(newToken: string, newUsername: string, newRole: string) {
    setToken(newToken)
    setUsername(newUsername)
    setRole(newRole)
  }

  function handleLogout() {
    localStorage.removeItem('auth_token')
    localStorage.removeItem('auth_username')
    localStorage.removeItem('auth_role')
    setToken(null)
    setUsername(null)
    setRole(null)
  }

  if (!token) {
    return <Login onLogin={handleLogin} />
  }

  return (
    <div className="flex h-screen bg-slate-50">
      {/* Global sidebar nav */}
      <aside className="w-14 bg-slate-900 flex flex-col items-center py-4 gap-2 shrink-0 z-10">
        <div className="w-8 h-8 bg-gradient-to-br from-blue-500 to-indigo-600 rounded-lg flex items-center justify-center text-white text-sm font-bold mb-4">
          AI
        </div>
        <NavButton icon="💬" label={t('nav.chat')}        active={view === 'chat'}        onClick={() => setView('chat')} />
        <NavButton icon="📚" label={t('nav.elibrary')}    active={view === 'elibrary'}    onClick={() => setView('elibrary')} />
        <NavButton icon="◉"  label={t('nav.meetings')}    active={view === 'meetings'}    onClick={() => setView('meetings')} />
        <NavButton icon="▦"  label={t('nav.performance')} active={view === 'performance'} onClick={() => setView('performance')} />

        {/* Bottom: user avatar + logout */}
        <div className="mt-auto flex flex-col items-center gap-3 pb-1">
          <div
            className="w-8 h-8 bg-slate-700 rounded-full flex items-center justify-center text-white text-xs font-bold uppercase cursor-default"
            title={`${username} · ${ROLE_LABELS[role ?? ''] ?? role}`}
          >
            {username?.[0] ?? '?'}
          </div>
          <button
            onClick={handleLogout}
            title="Sign out"
            className="w-10 h-10 rounded-xl flex flex-col items-center justify-center gap-0.5 text-red-400 hover:text-white hover:bg-red-600 transition-colors"
          >
            <svg xmlns="http://www.w3.org/2000/svg" className="w-4 h-4" fill="none" viewBox="0 0 24 24" stroke="currentColor" strokeWidth={2}>
              <path strokeLinecap="round" strokeLinejoin="round" d="M17 16l4-4m0 0l-4-4m4 4H7m6 4v1a2 2 0 01-2 2H5a2 2 0 01-2-2V7a2 2 0 012-2h6a2 2 0 012 2v1" />
            </svg>
            <span className="text-[9px] font-medium leading-none">Out</span>
          </button>
        </div>
      </aside>

      {/* Page content */}
      <div className="flex-1 flex min-w-0 relative">
        {/* Top-right: role badge + language switcher (non-chat pages only) */}
        <div className="absolute top-4 end-6 z-20 flex items-center gap-2">
          <span className="text-xs bg-blue-100 text-blue-700 px-2 py-1 rounded-full font-medium">
            {username} · {ROLE_LABELS[role ?? ''] ?? role}
          </span>
          {view !== 'chat' && <LanguageSwitcher />}
        </div>

        {view === 'chat'        && <Chat role={role} />}
        {view === 'elibrary'   && <ELibrary role={role} />}
        {view === 'meetings'   && <MeetingIntelligence />}
        {view === 'performance' && <ModelPerformance />}
      </div>
    </div>
  )
}

function NavButton({ icon, label, active, onClick }: {
  icon: string; label: string; active: boolean; onClick: () => void
}) {
  return (
    <button
      onClick={onClick}
      title={label}
      className={`w-10 h-10 rounded-xl flex items-center justify-center text-lg transition-colors ${
        active ? 'bg-blue-600 text-white' : 'text-slate-400 hover:bg-slate-800 hover:text-white'
      }`}
    >
      {icon}
    </button>
  )
}
