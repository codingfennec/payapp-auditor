import { useEffect, useState } from 'react'

const TOKEN_KEY = 'payapp.token'

function api(path, token, options = {}) {
  return fetch(path, {
    ...options,
    headers: {
      'Content-Type': 'application/json',
      ...(token ? { Authorization: `Bearer ${token}` } : {}),
      ...(options.headers || {}),
    },
  }).then(async (res) => {
    if (res.status === 401) {
      localStorage.removeItem(TOKEN_KEY)
      throw new Error('Session expired — please sign in again.')
    }
    const body = await res.json().catch(() => ({}))
    if (!res.ok) throw new Error(body.detail || `Request failed (${res.status})`)
    return body
  })
}

function Login({ onLoggedIn }) {
  const [mode, setMode] = useState('login')
  const [form, setForm] = useState({ name: '', email: '', password: '', company: '' })
  const [error, setError] = useState('')
  const [busy, setBusy] = useState(false)

  async function submit(e) {
    e.preventDefault()
    setBusy(true)
    setError('')
    try {
      const path = mode === 'login' ? '/api/auth/login' : '/api/auth/register'
      const body = mode === 'login'
        ? { email: form.email, password: form.password }
        : { ...form, role: 'subcontractor' }
      const data = await api(path, null, { method: 'POST', body: JSON.stringify(body) })
      onLoggedIn(data.token, data.user)
    } catch (err) {
      setError(err.message)
    } finally {
      setBusy(false)
    }
  }

  return (
    <main className="auth-page">
      <div className="auth-card">
        <h1>PayApp Auditor</h1>
        <p className="muted">Subcontractor draw review &amp; lien waiver compliance</p>
        <div className="tabs">
          <button className={mode === 'login' ? 'tab active' : 'tab'} onClick={() => setMode('login')}>Sign in</button>
          <button className={mode === 'register' ? 'tab active' : 'tab'} onClick={() => setMode('register')}>Register</button>
        </div>
        <form onSubmit={submit}>
          {mode === 'register' && (
            <>
              <label>Name <input required value={form.name} onChange={(e) => setForm({ ...form, name: e.target.value })} /></label>
              <label>Company <input value={form.company} onChange={(e) => setForm({ ...form, company: e.target.value })} /></label>
            </>
          )}
          <label>Email <input type="email" required value={form.email} onChange={(e) => setForm({ ...form, email: e.target.value })} /></label>
          <label>Password <input type="password" required minLength={8} value={form.password} onChange={(e) => setForm({ ...form, password: e.target.value })} /></label>
          {error && <p className="error" role="alert">{error}</p>}
          <button className="btn primary" disabled={busy}>{busy ? '…' : mode === 'login' ? 'Sign in' : 'Create account'}</button>
        </form>
        <p className="muted small">
          Demo logins: owner@payapp.demo / pm@payapp.demo / accountant@payapp.demo / acme@payapp.demo — password <code>demo-password-not-a-secret</code>
        </p>
      </div>
    </main>
  )
}

const ROLE_LABELS = { owner: 'Owner', pm: 'Project Manager', accountant: 'Accountant', subcontractor: 'Subcontractor', auditor: 'Auditor' }

function Dashboard({ token, user, onLogout }) {
  const [tab, setTab] = useState('payapps')
  const [payApps, setPayApps] = useState(null)
  const [contracts, setContracts] = useState(null)
  const [projects, setProjects] = useState([])
  const [error, setError] = useState('')

  useEffect(() => {
    api('/api/projects', token).then(setProjects).catch((e) => setError(e.message))
    api('/api/pay-apps', token).then(setPayApps).catch((e) => setError(e.message))
    api('/api/projects/1/contracts', token).then(setContracts).catch(() => setContracts([]))
  }, [token])

  const cents = (c) => `$${(c / 100).toLocaleString('en-US', { minimumFractionDigits: 2 })}`

  return (
    <main className="app">
      <header className="topbar">
        <div>
          <strong>PayApp Auditor</strong>
          <span className="badge">{ROLE_LABELS[user.role] || user.role}</span>
        </div>
        <div className="who">
          <span className="muted">{user.name}</span>
          <button className="btn" onClick={onLogout}>Sign out</button>
        </div>
      </header>

      {error && <p className="error" role="alert">{error}</p>}

      <nav className="tabs">
        <button className={tab === 'payapps' ? 'tab active' : 'tab'} onClick={() => setTab('payapps')}>Pay apps</button>
        <button className={tab === 'contracts' ? 'tab active' : 'tab'} onClick={() => setTab('contracts')}>Contracts</button>
        <button className={tab === 'projects' ? 'tab active' : 'tab'} onClick={() => setTab('projects')}>Projects</button>
      </nav>

      {tab === 'payapps' && (
        <section>
          <h2>Draw requests{user.role === 'subcontractor' ? ' (yours only)' : ''}</h2>
          {!payApps ? <p>Loading…</p> : payApps.length === 0 ? <p className="muted">No pay apps yet.</p> : (
            <ul className="cards">
              {payApps.map((p) => (
                <li key={p.id} className="card">
                  <div><strong>{p.pay_app_number}</strong> · <span className="muted">{p.period_start} → {p.period_end}</span></div>
                  <div className="muted">{p.company} · status: {p.status}</div>
                </li>
              ))}
            </ul>
          )}
        </section>
      )}

      {tab === 'contracts' && (
        <section>
          <h2>Contracts</h2>
          {!contracts ? <p>Loading…</p> : (
            <ul className="cards">
              {contracts.map((c) => (
                <li key={c.id} className="card">
                  <div><strong>{c.contract_number}</strong> · <span className="muted">{c.company}</span></div>
                  <div className="muted">Original {cents(c.original_amount_cents)} · retainage {c.retainage_pct}%</div>
                </li>
              ))}
            </ul>
          )}
        </section>
      )}

      {tab === 'projects' && (
        <section>
          <h2>Projects</h2>
          <ul className="cards">
            {projects.map((p) => (
              <li key={p.id} className="card">
                <div><strong>{p.name}</strong></div>
                <div className="muted">{p.owner_name} · budget {cents(p.budget_cents)} · {p.status}</div>
              </li>
            ))}
          </ul>
        </section>
      )}
    </main>
  )
}

export default function App() {
  const [session, setSession] = useState(null)
  const [checking, setChecking] = useState(true)

  useEffect(() => {
    const token = localStorage.getItem(TOKEN_KEY)
    if (!token) { setChecking(false); return }
    api('/api/auth/me', token)
      .then((data) => setSession({ token, user: data.user }))
      .catch(() => localStorage.removeItem(TOKEN_KEY))
      .finally(() => setChecking(false))
  }, [])

  if (checking) return <main className="auth-page"><p>Checking session…</p></main>
  if (!session) {
    return (
      <Login onLoggedIn={(token, user) => {
        localStorage.setItem(TOKEN_KEY, token)
        setSession({ token, user })
      }} />
    )
  }
  return (
    <Dashboard
      token={session.token}
      user={session.user}
      onLogout={() => { localStorage.removeItem(TOKEN_KEY); setSession(null) }}
    />
  )
}