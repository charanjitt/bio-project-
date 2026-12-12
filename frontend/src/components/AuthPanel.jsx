import { useState } from 'react'
import { api, authStorage } from '../lib/api.js'
import { ArrowRight } from './icons.jsx'

export default function AuthPanel({ onAuthenticated }) {
  const [mode, setMode] = useState('login')
  const [role, setRole] = useState('clinician')
  const [email, setEmail] = useState('')
  const [password, setPassword] = useState('')
  const [fullName, setFullName] = useState('')
  const [age, setAge] = useState('28')
  const [sex, setSex] = useState('female')
  const [fitzpatrick, setFitzpatrick] = useState('4')
  const [loading, setLoading] = useState(false)
  const [error, setError] = useState(null)

  async function handleSubmit(e) {
    e.preventDefault()
    setLoading(true)
    setError(null)
    try {
      const res =
        mode === 'login'
          ? await api.login({ email: email.trim(), password })
          : await api.register({
              email: email.trim(),
              full_name: fullName.trim(),
              password,
              role,
              age: role === 'patient' ? Number(age) : null,
              sex: role === 'patient' ? sex : null,
              skin_tone_fitzpatrick:
                role === 'patient' && fitzpatrick ? Number(fitzpatrick) : null,
            })
      authStorage.setToken(res.access_token)
      await onAuthenticated(res.user)
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Authentication failed')
    } finally {
      setLoading(false)
    }
  }

  return (
    <div className="auth-shell">
      <div className="card card--highlight">
        <div className="card__head">
          <div>
            <h3 className="card__title">
              {mode === 'login' ? 'Sign in to VitaScan' : 'Create Clinical Account'}
            </h3>
            <p className="card__sub">
              Salted PBKDF2 + HS256 JWT session for clinicians and patients.
            </p>
          </div>
        </div>

        <div className="seg" role="tablist" aria-label="Authentication mode">
          <button
            type="button"
            className={mode === 'login' ? 'is-active' : ''}
            onClick={() => {
              setMode('login')
              setError(null)
            }}
          >
            Sign In
          </button>
          <button
            type="button"
            className={mode === 'register' ? 'is-active' : ''}
            onClick={() => {
              setMode('register')
              setError(null)
            }}
          >
            Register
          </button>
        </div>

        {error && <div className="ws__alert">{error}</div>}

        <form onSubmit={handleSubmit} className="form-grid">
          {mode === 'register' && (
            <>
              <div className="seg" role="group" aria-label="Account role">
                <button
                  type="button"
                  className={role === 'clinician' ? 'is-active' : ''}
                  onClick={() => setRole('clinician')}
                >
                  Clinician
                </button>
                <button
                  type="button"
                  className={role === 'patient' ? 'is-active' : ''}
                  onClick={() => setRole('patient')}
                >
                  Patient
                </button>
              </div>

              <div className="field">
                <label htmlFor="auth-name">Full Name</label>
                <input
                  id="auth-name"
                  className="input"
                  placeholder={role === 'clinician' ? 'Dr. Meera Sen' : 'Kiran Verma'}
                  value={fullName}
                  onChange={(e) => setFullName(e.target.value)}
                  required
                />
              </div>
            </>
          )}

          <div className="field">
            <label htmlFor="auth-email">Email</label>
            <input
              id="auth-email"
              type="email"
              className="input"
              placeholder="clinician@vitascan.local"
              value={email}
              onChange={(e) => setEmail(e.target.value)}
              required
            />
          </div>

          <div className="field">
            <label htmlFor="auth-pass">Password</label>
            <input
              id="auth-pass"
              type="password"
              className="input"
              minLength={mode === 'register' ? 8 : 1}
              placeholder={mode === 'register' ? 'At least 8 characters' : 'Enter password'}
              value={password}
              onChange={(e) => setPassword(e.target.value)}
              required
            />
          </div>

          {mode === 'register' && role === 'patient' && (
            <div className="form-row">
              <div className="field">
                <label htmlFor="auth-age">Age</label>
                <input
                  id="auth-age"
                  type="number"
                  className="input"
                  min="0"
                  max="125"
                  value={age}
                  onChange={(e) => setAge(e.target.value)}
                  required
                />
              </div>
              <div className="field">
                <label htmlFor="auth-sex">Sex</label>
                <select
                  id="auth-sex"
                  className="select"
                  value={sex}
                  onChange={(e) => setSex(e.target.value)}
                >
                  <option value="female">Female</option>
                  <option value="male">Male</option>
                  <option value="other">Other</option>
                </select>
              </div>
              <div className="field">
                <label htmlFor="auth-fitz">Fitzpatrick (1–6)</label>
                <select
                  id="auth-fitz"
                  className="select"
                  value={fitzpatrick}
                  onChange={(e) => setFitzpatrick(e.target.value)}
                >
                  {[1, 2, 3, 4, 5, 6].map((n) => (
                    <option key={n} value={n}>Type {n}</option>
                  ))}
                </select>
              </div>
            </div>
          )}

          <button type="submit" className="btn-glow" style={{ justifyContent: 'center' }} disabled={loading}>
            <span>{loading ? 'Please wait...' : mode === 'login' ? 'Sign in' : 'Create account'}</span>
            <ArrowRight />
          </button>
        </form>
      </div>
    </div>
  )
}
