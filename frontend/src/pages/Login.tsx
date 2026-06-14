import { useState } from 'react'
import { login } from '../api/client'

interface Props {
  onLogin: (token: string, username: string, role: string) => void
}

export default function Login({ onLogin }: Props) {
  const [username, setUsername] = useState('')
  const [password, setPassword] = useState('')
  const [error, setError] = useState('')
  const [loading, setLoading] = useState(false)

  async function handleSubmit(e: React.FormEvent) {
    e.preventDefault()
    setError('')
    setLoading(true)
    try {
      const data = await login(username.trim(), password)
      localStorage.setItem('auth_token', data.access_token)
      localStorage.setItem('auth_username', data.username)
      localStorage.setItem('auth_role', data.role)
      onLogin(data.access_token, data.username, data.role)
    } catch (err: any) {
      setError(err.message || 'Invalid username or password')
    } finally {
      setLoading(false)
    }
  }

  return (
    <div className="min-h-screen bg-slate-900 flex items-center justify-center p-4">
      <div className="w-full max-w-sm">
        {/* Logo */}
        <div className="flex flex-col items-center mb-8">
          <div className="w-14 h-14 bg-gradient-to-br from-blue-500 to-indigo-600 rounded-2xl flex items-center justify-center text-white text-2xl font-bold mb-4 shadow-lg">
            AI
          </div>
          <h1 className="text-white text-2xl font-semibold">Enterprise AI Platform</h1>
          <p className="text-slate-400 text-sm mt-1">Sign in to continue</p>
        </div>

        {/* Form */}
        <form onSubmit={handleSubmit} className="bg-slate-800 rounded-2xl p-6 shadow-xl border border-slate-700 space-y-4">
          <div>
            <label className="block text-sm text-slate-300 mb-1.5">Username</label>
            <input
              type="text"
              value={username}
              onChange={e => setUsername(e.target.value)}
              placeholder="e.g. yash"
              autoComplete="username"
              required
              className="w-full bg-slate-700 border border-slate-600 rounded-lg px-3 py-2.5 text-white placeholder-slate-500 text-sm focus:outline-none focus:ring-2 focus:ring-blue-500 focus:border-transparent"
            />
          </div>

          <div>
            <label className="block text-sm text-slate-300 mb-1.5">Password</label>
            <input
              type="password"
              value={password}
              onChange={e => setPassword(e.target.value)}
              placeholder="••••••••"
              autoComplete="current-password"
              required
              className="w-full bg-slate-700 border border-slate-600 rounded-lg px-3 py-2.5 text-white placeholder-slate-500 text-sm focus:outline-none focus:ring-2 focus:ring-blue-500 focus:border-transparent"
            />
          </div>

          {error && (
            <div className="bg-red-900/40 border border-red-700 rounded-lg px-3 py-2 text-red-300 text-sm">
              {error}
            </div>
          )}

          <button
            type="submit"
            disabled={loading}
            className="w-full bg-blue-600 hover:bg-blue-500 disabled:opacity-50 disabled:cursor-not-allowed text-white font-medium py-2.5 rounded-lg text-sm transition-colors"
          >
            {loading ? 'Signing in…' : 'Sign in'}
          </button>
        </form>

        {/* Test users hint */}
        <div className="mt-4 bg-slate-800/50 border border-slate-700 rounded-xl p-4">
          <p className="text-slate-400 text-xs font-medium mb-2">Test accounts (password = username + 123)</p>
          <div className="grid grid-cols-2 gap-1 text-xs">
            {[
              { user: 'shiva', role: 'Executive', dept: 'Finance' },
              { user: 'krishnan', role: 'Executive', dept: 'Engineering' },
              { user: 'yash', role: 'Compliance', dept: 'Legal' },
              { user: 'navneet', role: 'IT Admin', dept: 'IT' },
              { user: 'parul', role: 'General', dept: 'HR' },
            ].map(u => (
              <button
                key={u.user}
                type="button"
                onClick={() => { setUsername(u.user); setPassword(u.user + '123') }}
                className="text-left text-slate-400 hover:text-slate-200 hover:bg-slate-700 rounded px-2 py-1 transition-colors"
              >
                <span className="font-medium text-slate-300">{u.user}</span>
                <span className="text-slate-500"> · {u.role}</span>
              </button>
            ))}
          </div>
        </div>
      </div>
    </div>
  )
}
