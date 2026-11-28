import { useState, type FormEvent } from 'react'
import { ApiError } from '../api'
import { useAuth } from '../auth'

export default function Login() {
  const { login, signup } = useAuth()
  const [creating, setCreating] = useState(false)
  const [email, setEmail] = useState('')
  const [password, setPassword] = useState('')
  const [error, setError] = useState<ApiError | null>(null)
  const [busy, setBusy] = useState(false)

  async function submit(e: FormEvent) {
    e.preventDefault()
    setBusy(true)
    setError(null)
    try {
      await (creating ? signup : login)(email, password)
    } catch (err) {
      setError(err instanceof ApiError ? err : new ApiError(0, [{ reason: 'Could not reach the server' }]))
    } finally {
      setBusy(false)
    }
  }

  return (
    <main className="auth">
      <h1 className="wordmark">kiln</h1>
      <p className="muted">Launch containers like small cloud servers.</p>

      <form onSubmit={submit} className="card stack">
        <h2>{creating ? 'Create an account' : 'Sign in'}</h2>
        <label>
          Email
          <input type="email" value={email} onChange={(e) => setEmail(e.target.value)} required autoFocus />
          {error?.forField('email') && <span className="field-error">{error.forField('email')}</span>}
        </label>
        <label>
          Password
          <input
            type="password"
            value={password}
            onChange={(e) => setPassword(e.target.value)}
            minLength={creating ? 8 : undefined}
            required
          />
          {creating && <span className="hint">At least 8 characters.</span>}
          {error?.forField('password') && <span className="field-error">{error.forField('password')}</span>}
        </label>
        {error && !error.forField('email') && !error.forField('password') && (
          <p className="error" role="alert">{error.message}</p>
        )}
        <button className="primary" disabled={busy}>
          {busy ? 'Please wait' : creating ? 'Create account' : 'Sign in'}
        </button>
        <button type="button" className="link" onClick={() => { setCreating(!creating); setError(null) }}>
          {creating ? 'I already have an account' : 'Create an account'}
        </button>
      </form>
    </main>
  )
}
