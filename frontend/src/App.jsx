import { useCallback, useEffect, useState } from 'react'

const TOKEN_KEY = 'payapp.token'

function api(path, token, options = {}) {
  return fetch(path, {
    ...options,
    headers: {
      ...(options.body instanceof FormData ? {} : { 'Content-Type': 'application/json' }),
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

const cents = (c) => `$${(c / 100).toLocaleString('en-US', { minimumFractionDigits: 2 })}`

/** Parse a dollar string like "1,234.56" or "1234.5" into cents. */
function dollarsToCents(text) {
  const n = Number(String(text).replace(/[$,]/g, ''))
  if (!Number.isFinite(n)) return null
  return Math.round(n * 100)
}

function TotalsPanel({ totals }) {
  if (!totals) return null
  const ok = totals.within_tolerance
  return (
    <div className="totals-panel">
      <div><span className="muted">SOV total</span><strong>{cents(totals.sov_total_cents)}</strong></div>
      <div><span className="muted">Contract value</span><strong>{cents(totals.contract_value_cents)}</strong></div>
      <div><span className="muted">Retainage</span><strong>{cents(totals.retainage_cents)}</strong></div>
      <div><span className="muted">Difference</span><strong className={ok ? 'ok' : 'error'}>{cents(totals.diff_cents)}</strong></div>
      <div className={`pill ${ok ? 'ok' : 'error'}`}>{ok ? 'Reconciled' : 'Out of tolerance'}</div>
    </div>
  )
}

function SovEditor({ token, contractId, canEdit, onNotice }) {
  const [lines, setLines] = useState(null)
  const [totals, setTotals] = useState(null)
  const [form, setForm] = useState({ line_number: '', description: '', budget: '' })
  const [editingId, setEditingId] = useState(null)
  const [busy, setBusy] = useState(false)

  const load = useCallback(() => {
    api(`/api/contracts/${contractId}/sov`, token)
      .then((data) => { setLines(data.lines); setTotals(data.totals) })
      .catch((e) => onNotice(e.message))
  }, [token, contractId, onNotice])

  useEffect(() => { load() }, [load])

  /** Recompute the totals panel locally from the current lines (immediate feedback). */
  function recomputeLocal(nextLines) {
    if (!totals) return
    const sov = nextLines.reduce((s, l) => s + l.budget_cents, 0)
    const diff = sov - totals.contract_value_cents
    setTotals({ ...totals, sov_total_cents: sov, diff_cents: diff,
      within_tolerance: Math.abs(diff) <= totals.tolerance_cents })
  }

  async function submit(e) {
    e.preventDefault()
    const budget = dollarsToCents(form.budget)
    if (budget === null || budget < 0) { onNotice('Budget must be a non-negative dollar amount.'); return }
    setBusy(true)
    try {
      const body = { line_number: Number(form.line_number), description: form.description, budget_cents: budget }
      if (editingId) {
        await api(`/api/sov-lines/${editingId}`, token, { method: 'PUT', body: JSON.stringify(body) })
      } else {
        await api(`/api/contracts/${contractId}/sov`, token, { method: 'POST', body: JSON.stringify(body) })
      }
      setForm({ line_number: '', description: '', budget: '' })
      setEditingId(null)
      load()
    } catch (err) {
      onNotice(err.message)
    } finally {
      setBusy(false)
    }
  }

  async function saveEdit(line, patch) {
    // optimistic: apply locally and recompute totals immediately
    const nextLines = lines.map((l) => (l.id === line.id ? { ...l, ...patch } : l))
    setLines(nextLines)
    recomputeLocal(nextLines)
    try {
      const data = await api(`/api/sov-lines/${line.id}`, token, {
        method: 'PUT',
        body: JSON.stringify({ line_number: patch.line_number ?? line.line_number,
          description: patch.description ?? line.description,
          budget_cents: patch.budget_cents ?? line.budget_cents }),
      })
      setTotals(data.totals)  // authoritative totals from the server
    } catch (err) {
      onNotice(err.message)
      load()  // roll back to server state on failure
    }
  }

  async function remove(line) {
    try {
      await api(`/api/sov-lines/${line.id}`, token, { method: 'DELETE' })
      load()
    } catch (err) {
      onNotice(err.message)
    }
  }

  return (
    <section className="sov">
      <h3>Schedule of values</h3>
      {!lines ? <p>Loading…</p> : (
        <>
          <ul className="sov-lines">
            {lines.map((l) => (
              <li key={l.id} className="sov-row">
                <div className="sov-main">
                  <span className="sov-num">#{l.line_number}</span>
                  <span className="sov-desc">{l.description}</span>
                </div>
                <div className="sov-side">
                  <strong>{cents(l.budget_cents)}</strong>
                  {canEdit && (
                    <span className="sov-actions">
                      <button className="btn small" onClick={() => {
                        setEditingId(l.id)
                        setForm({ line_number: String(l.line_number), description: l.description, budget: (l.budget_cents / 100).toFixed(2) })
                      }}>Edit</button>
                      <button className="btn small" onClick={() => remove(l)}>Delete</button>
                    </span>
                  )}
                </div>
              </li>
            ))}
          </ul>
          <TotalsPanel totals={totals} />
          {canEdit && (
            <form className="sov-form" onSubmit={submit}>
              <label>Line # <input type="number" min="1" required value={form.line_number} onChange={(e) => setForm({ ...form, line_number: e.target.value })} /></label>
              <label className="grow">Description <input required maxLength={400} value={form.description} onChange={(e) => setForm({ ...form, description: e.target.value })} /></label>
              <label>Budget $ <input required inputMode="decimal" value={form.budget} onChange={(e) => setForm({ ...form, budget: e.target.value })} placeholder="0.00" /></label>
              <button className="btn primary" disabled={busy}>{busy ? '…' : editingId ? 'Save line' : 'Add line'}</button>
              {editingId && <button type="button" className="btn" onClick={() => { setEditingId(null); setForm({ line_number: '', description: '', budget: '' }) }}>Cancel</button>}
            </form>
          )}
        </>
      )}
    </section>
  )
}

function ImportPanel({ token, contractId, canEdit, onNotice, onImported }) {
  const [file, setFile] = useState(null)
  const [preview, setPreview] = useState(null)
  const [busy, setBusy] = useState(false)
  const [manual, setManual] = useState({ number: '', start: '', end: '' })
  const [manualLines, setManualLines] = useState([{ line_number: '1', completed: '', stored: '' }])

  async function doPreview() {
    if (!file) return
    setBusy(true)
    try {
      const form = new FormData()
      form.append('file', file)
      setPreview(await api(`/api/contracts/${contractId}/pay-apps/import/preview`, token, { method: 'POST', body: form }))
    } catch (err) { onNotice(err.message) } finally { setBusy(false) }
  }

  async function doImport() {
    if (!file) return
    setBusy(true)
    try {
      const form = new FormData()
      form.append('file', file)
      const res = await api(`/api/contracts/${contractId}/pay-apps/import`, token, { method: 'POST', body: form })
      onNotice(`Imported: ${res.created.length} created, ${res.updated.length} updated, ${res.error_count} row errors.`)
      setFile(null); setPreview(null)
      onImported()
    } catch (err) { onNotice(err.message) } finally { setBusy(false) }
  }

  async function addManual(e) {
    e.preventDefault()
    setBusy(true)
    try {
      const lines = manualLines
        .filter((l) => l.line_number !== '')
        .map((l) => ({ line_number: Number(l.line_number),
          completed_to_date_cents: dollarsToCents(l.completed) ?? 0,
          stored_materials_cents: dollarsToCents(l.stored) ?? 0 }))
      await api(`/api/contracts/${contractId}/pay-apps`, token, {
        method: 'POST',
        body: JSON.stringify({ pay_app_number: manual.number, period_start: manual.start, period_end: manual.end, lines }),
      })
      onNotice('Pay app saved.')
      setManual({ number: '', start: '', end: '' })
      setManualLines([{ line_number: '1', completed: '', stored: '' }])
      onImported()
    } catch (err) { onNotice(err.message) } finally { setBusy(false) }
  }

  return (
    <section className="import-panel">
      <h3>Pay application intake</h3>
      {canEdit ? (
        <>
          <form className="inline-form" onSubmit={(e) => { e.preventDefault(); doPreview() }}>
            <label className="grow">File (.csv / .xlsx)
              <input type="file" accept=".csv,.xlsx" onChange={(e) => { setFile(e.target.files[0] || null); setPreview(null) }} />
            </label>
            <button className="btn" disabled={busy || !file}>Preview</button>
            <button className="btn primary" disabled={busy || !file} onClick={doImport}>Import</button>
          </form>
          {preview && (
            <div className="preview">
              <p className="muted">{preview.rows.length} rows · {preview.error_count} errors</p>
              <div className="preview-scroll">
                <table className="preview-table">
                  <thead><tr><th>Row</th><th>App</th><th>Period</th><th>Line</th><th>Completed</th><th>Stored</th><th>Errors</th></tr></thead>
                  <tbody>
                    {preview.rows.map((r) => (
                      <tr key={r.row_number} className={r.ok ? '' : 'row-error'}>
                        <td>{r.row_number}</td><td>{r.pay_app_number}</td>
                        <td>{r.period_start} → {r.period_end}</td><td>{r.line}</td>
                        <td>{cents(r.completed_to_date_cents)}</td><td>{cents(r.stored_materials_cents)}</td>
                        <td>{r.errors.join('; ')}</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            </div>
          )}
          <form className="sov-form" onSubmit={addManual}>
            <label>App # <input required maxLength={64} value={manual.number} onChange={(e) => setManual({ ...manual, number: e.target.value })} /></label>
            <label>Period start <input type="date" value={manual.start} onChange={(e) => setManual({ ...manual, start: e.target.value })} /></label>
            <label>Period end <input type="date" value={manual.end} onChange={(e) => setManual({ ...manual, end: e.target.value })} /></label>
            {manualLines.map((l, i) => (
              <div className="manual-line" key={i}>
                <label>Line # <input required type="number" min="1" value={l.line_number} onChange={(e) => setManualLines(manualLines.map((x, j) => j === i ? { ...x, line_number: e.target.value } : x))} /></label>
                <label>Completed $ <input inputMode="decimal" value={l.completed} onChange={(e) => setManualLines(manualLines.map((x, j) => j === i ? { ...x, completed: e.target.value } : x))} placeholder="0.00" /></label>
                <label>Stored $ <input inputMode="decimal" value={l.stored} onChange={(e) => setManualLines(manualLines.map((x, j) => j === i ? { ...x, stored: e.target.value } : x))} placeholder="0.00" /></label>
                {manualLines.length > 1 && <button type="button" className="btn small" onClick={() => setManualLines(manualLines.filter((_, j) => j !== i))}>✕</button>}
              </div>
            ))}
            <button type="button" className="btn small" onClick={() => setManualLines([...manualLines, { line_number: '', completed: '', stored: '' }])}>+ line</button>
            <button className="btn primary" disabled={busy}>Save pay app</button>
          </form>
        </>
      ) : <p className="muted">Import requires an office role.</p>}
    </section>
  )
}

function WaiverPanel({ token, contractId, canEdit, onNotice }) {
  const [status, setStatus] = useState(null)
  const [form, setForm] = useState({ pay_app_number: '', waiver_type: 'conditional', scope: 'partial', amount: '', received: true })
  const [busy, setBusy] = useState(false)

  const load = useCallback(() => {
    api(`/api/contracts/${contractId}/waiver-status`, token)
      .then(setStatus)
      .catch((e) => onNotice(e.message))
  }, [token, contractId, onNotice])
  useEffect(() => { load() }, [load])

  async function addWaiver(e) {
    e.preventDefault()
    const amount = dollarsToCents(form.amount || '0')
    if (amount === null || amount < 0) { onNotice('Amount must be a non-negative dollar value.'); return }
    setBusy(true)
    try {
      await api(`/api/contracts/${contractId}/lien-waivers`, token, {
        method: 'POST',
        body: JSON.stringify({ pay_app_number: form.pay_app_number, waiver_type: form.waiver_type,
          scope: form.scope, amount_cents: amount, received: form.received }),
      })
      setForm({ ...form, amount: '' })
      load()
    } catch (err) { onNotice(err.message) } finally { setBusy(false) }
  }

  async function removeWaiver(w) {
    try {
      await api(`/api/lien-waivers/${w.id}`, token, { method: 'DELETE' })
      load()
    } catch (err) { onNotice(err.message) }
  }

  async function runWaiverAudit() {
    setBusy(true)
    try {
      await api(`/api/contracts/${contractId}/waiver-audit`, token, { method: 'POST' })
      load()
    } catch (err) { onNotice(err.message) } finally { setBusy(false) }
  }

  return (
    <section className="import-panel">
      <h3>Lien waivers</h3>
      {!status ? <p>Loading…</p> : (
        <>
          <p className="muted">
            State rule: {status.rule.name}
            {status.rule.preliminary_notice_required && ' · preliminary notice required'}
            {status.state ? ` (${status.state})` : ' (default rule)'}
          </p>
          <ul className="sov-lines">
            {status.payments.map((p) => (
              <li key={p.pay_app_number} className="sov-row">
                <div className="sov-main">
                  <span>{p.pay_app_number}</span>
                  {p.is_final && <span className="badge">final</span>}
                </div>
                <div className="sov-side waiver-badges">
                  <span className={`badge ${p.conditional_received ? 'ok' : 'warn'}`}>
                    conditional {p.conditional_received ? '✓' : 'missing'}
                  </span>
                  <span className={`badge ${p.unconditional_received ? 'ok' : (p.is_final ? 'error' : 'warn')}`}>
                    unconditional {p.unconditional_received ? '✓' : p.is_final ? 'missing (final)' : 'missing'}
                  </span>
                </div>
              </li>
            ))}
          </ul>
          {status.findings.length > 0 && (
            <ul className="findings">
              {status.findings.map((f, i) => (
                <li key={i} className={`finding sev-${f.severity}`}>
                  <div><strong>{f.rule}</strong> <span className="badge">{f.severity}</span></div>
                  <div>{f.message}</div>
                </li>
              ))}
            </ul>
          )}
          {canEdit && (
            <div className="card-actions">
              <button className="btn" disabled={busy} onClick={runWaiverAudit}>
                {busy ? '…' : 'Run waiver audit'}
              </button>
            </div>
          )}
          {canEdit && (
            <form className="sov-form" onSubmit={addWaiver}>
              <label>Pay app # <input required maxLength={64} value={form.pay_app_number} onChange={(e) => setForm({ ...form, pay_app_number: e.target.value })} /></label>
              <label>Type
                <select value={form.waiver_type} onChange={(e) => setForm({ ...form, waiver_type: e.target.value })}>
                  <option value="conditional">Conditional</option>
                  <option value="unconditional">Unconditional</option>
                </select>
              </label>
              <label>Scope
                <select value={form.scope} onChange={(e) => setForm({ ...form, scope: e.target.value })}>
                  <option value="partial">Partial</option>
                  <option value="final">Final</option>
                </select>
              </label>
              <label>Amount $ <input inputMode="decimal" value={form.amount} onChange={(e) => setForm({ ...form, amount: e.target.value })} placeholder="0.00" /></label>
              <label className="check"><input type="checkbox" checked={form.received} onChange={(e) => setForm({ ...form, received: e.target.checked })} /> Received</label>
              <button className="btn primary" disabled={busy}>{busy ? '…' : 'Save waiver'}</button>
            </form>
          )}
        </>
      )}
    </section>
  )
}

/** Change orders + EAC forecast panel with variance badge. */
function ChangeOrderPanel({ token, contractId, canEdit, onNotice }) {
  const [data, setData] = useState(null)
  const [forecast, setForecast] = useState(null)
  const [form, setForm] = useState({ co_number: '', description: '', amount: '', approved: true })
  const [busy, setBusy] = useState(false)

  const load = useCallback(() => {
    Promise.all([
      api(`/api/contracts/${contractId}/change-orders`, token),
      api(`/api/contracts/${contractId}/forecast`, token),
    ]).then(([cos, fc]) => { setData(cos); setForecast(fc) })
      .catch((e) => onNotice(e.message))
  }, [token, contractId, onNotice])
  useEffect(() => { load() }, [load])

  async function addCO(e) {
    e.preventDefault()
    const amount = dollarsToCents(form.amount)
    if (amount === null) { onNotice('Amount must be a dollar value (negative = credit).'); return }
    setBusy(true)
    try {
      await api(`/api/contracts/${contractId}/change-orders`, token, {
        method: 'POST',
        body: JSON.stringify({ co_number: form.co_number, description: form.description,
          amount_cents: amount, approved: form.approved }),
      })
      setForm({ co_number: '', description: '', amount: '', approved: true })
      load()
    } catch (err) { onNotice(err.message) } finally { setBusy(false) }
  }

  async function toggleApproved(co) {
    setBusy(true)
    try {
      await api(`/api/change-orders/${co.id}/approve?approved=${!co.approved}`, token, { method: 'POST' })
      load()
    } catch (err) { onNotice(err.message) } finally { setBusy(false) }
  }

  async function removeCO(co) {
    setBusy(true)
    try {
      await api(`/api/change-orders/${co.id}`, token, { method: 'DELETE' })
      load()
    } catch (err) { onNotice(err.message) } finally { setBusy(false) }
  }

  return (
    <section className="import-panel">
      <h3>Change orders &amp; forecast</h3>
      {!data || !forecast ? <p>Loading…</p> : (
        <>
          <div className="stat-grid">
            <div className="stat"><span className="muted">Billed to date</span><strong>{cents(forecast.billed_to_date_cents)}</strong></div>
            <div className="stat"><span className="muted">Committed (approved COs)</span><strong>{cents(forecast.committed_cents)}</strong></div>
            <div className="stat"><span className="muted">Remaining estimate</span><strong>{cents(forecast.remaining_estimate_cents)}</strong></div>
            <div className="stat"><span className="muted">EAC forecast</span><strong>{cents(forecast.eac_cents)}</strong></div>
            <div className="stat">
              <span className="muted">Variance vs contract value</span>
              <strong className={forecast.over_budget ? 'error' : 'ok'}>{cents(forecast.variance_cents)}</strong>
            </div>
          </div>
          <p>
            <span className={`badge ${forecast.over_budget ? 'error' : 'ok'}`}>
              {forecast.over_budget
                ? `Over budget by ${cents(forecast.variance_cents)}`
                : 'Within budget'}
            </span>
            {forecast.unapproved_cents > 0 && (
              <span className="badge warn"> {cents(forecast.unapproved_cents)} pending approval</span>
            )}
          </p>
          <ul className="sov-lines">
            {data.change_orders.length === 0 && <li className="sov-row muted">No change orders yet.</li>}
            {data.change_orders.map((co) => (
              <li key={co.id} className="sov-row">
                <div className="sov-main">
                  <span className="sov-num">{co.co_number}</span>
                  <span className="sov-desc">{co.description || '—'}</span>
                </div>
                <div className="sov-side">
                  <strong className={co.amount_cents < 0 ? 'ok' : ''}>
                    {co.amount_cents < 0 ? `credit ${cents(-co.amount_cents)}` : cents(co.amount_cents)}
                  </strong>
                  <span className={`badge ${co.approved ? 'ok' : 'warn'}`}>
                    {co.approved ? 'approved' : 'pending'}
                  </span>
                  {canEdit && (
                    <span className="sov-actions">
                      <button className="btn small" disabled={busy} onClick={() => toggleApproved(co)}>
                        {co.approved ? 'Unapprove' : 'Approve'}
                      </button>
                      <button className="btn small" disabled={busy} onClick={() => removeCO(co)}>Delete</button>
                    </span>
                  )}
                </div>
              </li>
            ))}
          </ul>
          {canEdit && (
            <form className="sov-form" onSubmit={addCO}>
              <label>CO # <input required maxLength={64} value={form.co_number} onChange={(e) => setForm({ ...form, co_number: e.target.value })} /></label>
              <label className="grow">Description <input maxLength={400} value={form.description} onChange={(e) => setForm({ ...form, description: e.target.value })} /></label>
              <label>Amount $ (negative = credit) <input required inputMode="decimal" value={form.amount} onChange={(e) => setForm({ ...form, amount: e.target.value })} placeholder="0.00" /></label>
              <label className="check"><input type="checkbox" checked={form.approved} onChange={(e) => setForm({ ...form, approved: e.target.checked })} /> Approved</label>
              <button className="btn primary" disabled={busy}>{busy ? '…' : 'Add CO'}</button>
            </form>
          )}
        </>
      )}
    </section>
  )
}

function ContractDetail({ token, contractId, canEdit, onNotice, onBack }) {
  const [contract, setContract] = useState(null)
  useEffect(() => {
    api(`/api/contracts/${contractId}`, token).then(setContract).catch((e) => onNotice(e.message))
  }, [token, contractId, onNotice])
  if (!contract) return <p>Loading…</p>
  return (
    <section>
      <button className="btn" onClick={onBack}>← Back</button>
      <h2>{contract.contract_number}</h2>
      <dl className="kv">
        <dt>Subcontractor</dt><dd>{contract.sub_name} · {contract.company}</dd>
        <dt>Original amount</dt><dd>{cents(contract.original_amount_cents)}</dd>
        <dt>Remaining estimate</dt><dd>{cents(contract.remaining_estimate_cents)}</dd>
        <dt>Retainage</dt><dd>{contract.retainage_pct}%</dd>
        <dt>Status</dt><dd>{contract.status}</dd>
      </dl>
      <ChangeOrderPanel token={token} contractId={contractId} canEdit={canEdit} onNotice={onNotice} />
      <SovEditor token={token} contractId={contractId} canEdit={canEdit} onNotice={onNotice} />
      <ImportPanel token={token} contractId={contractId} canEdit={canEdit} onNotice={onNotice} onImported={() => {}} />
      <WaiverPanel token={token} contractId={contractId} canEdit={canEdit} onNotice={onNotice} />
    </section>
  )
}

function ProjectDetail({ token, project, canEdit, onNotice, onBack, onOpenContract }) {
  const [contracts, setContracts] = useState(null)
  const [form, setForm] = useState({ contract_number: '', amount: '', retainage: '10' })
  const [busy, setBusy] = useState(false)

  const load = useCallback(() => {
    api(`/api/projects/${project.id}/contracts`, token).then(setContracts).catch((e) => onNotice(e.message))
  }, [token, project.id, onNotice])
  useEffect(() => { load() }, [load])

  async function addContract(e) {
    e.preventDefault()
    const amount = dollarsToCents(form.amount)
    const retainage = Number(form.retainage)
    if (amount === null || amount < 0) { onNotice('Amount must be a non-negative dollar value.'); return }
    if (!(retainage >= 0 && retainage <= 20)) { onNotice('Retainage must be between 0 and 20%.'); return }
    setBusy(true)
    try {
      await api(`/api/projects/${project.id}/contracts`, token, {
        method: 'POST',
        body: JSON.stringify({ contract_number: form.contract_number, original_amount_cents: amount, retainage_pct: retainage }),
      })
      setForm({ contract_number: '', amount: '', retainage: '10' })
      load()
    } catch (err) {
      onNotice(err.message)
    } finally {
      setBusy(false)
    }
  }

  return (
    <section>
      <button className="btn" onClick={onBack}>← Back</button>
      <h2>{project.name}</h2>
      <dl className="kv">
        <dt>Owner</dt><dd>{project.owner_name}</dd>
        <dt>Budget</dt><dd>{cents(project.budget_cents)}</dd>
        <dt>Status</dt><dd>{project.status}</dd>
      </dl>
      <h3>Contracts</h3>
      {!contracts ? <p>Loading…</p> : contracts.length === 0 ? <p className="muted">No contracts yet.</p> : (
        <ul className="cards">
          {contracts.map((c) => (
            <li key={c.id} className="card">
              <button className="card-link" onClick={() => onOpenContract(c.id)}>
                <strong>{c.contract_number}</strong> · <span className="muted">{c.company}</span>
                <div className="muted">Original {cents(c.original_amount_cents)} · retainage {c.retainage_pct}%</div>
              </button>
            </li>
          ))}
        </ul>
      )}
      <ProjectDashboard token={token} projectId={project.id} onNotice={onNotice} />
      {canEdit && (
        <form className="inline-form" onSubmit={addContract}>
          <label>Contract # <input required maxLength={64} value={form.contract_number} onChange={(e) => setForm({ ...form, contract_number: e.target.value })} /></label>
          <label>Original $ <input required inputMode="decimal" value={form.amount} onChange={(e) => setForm({ ...form, amount: e.target.value })} placeholder="0.00" /></label>
          <label>Retainage % <input type="number" min="0" max="20" step="0.1" value={form.retainage} onChange={(e) => setForm({ ...form, retainage: e.target.value })} /></label>
          <button className="btn primary" disabled={busy}>{busy ? '…' : 'Add contract'}</button>
        </form>
      )}
    </section>
  )
}

/** Dependency-free SVG cash-flow chart: cumulative billed over draw periods. */
function CashFlowChart({ points }) {
  if (!points || points.length === 0) return <p className="muted">No draws yet.</p>
  const W = 320, H = 110, PAD = 8
  const max = Math.max(...points.map((p) => p.cumulative_billed_cents), 1)
  const x = (i) => points.length === 1 ? W / 2
    : PAD + (i / (points.length - 1)) * (W - 2 * PAD)
  const y = (v) => H - PAD - (v / max) * (H - 2 * PAD)
  const line = points.map((p, i) => `${x(i)},${y(p.cumulative_billed_cents)}`).join(' ')
  return (
    <svg className="chart" viewBox={`0 0 ${W} ${H}`} role="img"
         aria-label="Cumulative billed cash flow chart">
      <line x1={PAD} y1={H - PAD} x2={W - PAD} y2={H - PAD} stroke="#d5ddd5" />
      <polyline points={line} fill="none" stroke="#1a7f3c" strokeWidth="2" />
      {points.map((p, i) => (
        <circle key={p.pay_app_id} cx={x(i)} cy={y(p.cumulative_billed_cents)} r="3.5" fill="#1a7f3c">
          <title>{`${p.pay_app_number} (${p.period_end}): ${cents(p.cumulative_billed_cents)} cumulative`}</title>
        </circle>
      ))}
    </svg>
  )
}

/** Project financial dashboard: billed / retainage / cost-to-complete + cash flow. */
function ProjectDashboard({ token, projectId, onNotice }) {
  const [data, setData] = useState(null)
  const load = useCallback(() => {
    api(`/api/projects/${projectId}/dashboard`, token).then(setData).catch((e) => onNotice(e.message))
  }, [token, projectId, onNotice])
  useEffect(() => { load() }, [load])

  if (!data) return <p className="muted">Loading dashboard…</p>
  return (
    <section>
      <h3>Financial dashboard</h3>
      <div className="stat-grid">
        <div className="stat"><span className="muted">Contract value</span><strong>{cents(data.contract_value_cents)}</strong></div>
        <div className="stat"><span className="muted">Billed to date</span><strong>{cents(data.billed_to_date_cents)}</strong></div>
        <div className="stat"><span className="muted">Retainage held</span><strong>{cents(data.retainage_held_cents)}</strong></div>
        <div className="stat"><span className="muted">Cost to complete</span><strong>{cents(data.cost_to_complete_cents)}</strong></div>
        <div className="stat"><span className="muted">Percent billed</span><strong>{data.percent_billed}%</strong></div>
      </div>
      <h4>Cash flow</h4>
      <CashFlowChart points={data.cash_flow} />
      {data.cash_flow.length > 0 && (
        <ul className="cash-list">
          {data.cash_flow.map((p) => (
            <li key={p.pay_app_id}>
              <span>{p.pay_app_number} · {p.contract_number}</span>
              <span className="muted">{p.period_end}</span>
              <span>+{cents(p.this_period_cents)}</span>
              <strong>{cents(p.cumulative_billed_cents)}</strong>
            </li>
          ))}
        </ul>
      )}
      <h4>Per contract</h4>
      <ul className="cash-list">
        {data.contracts.map((c) => (
          <li key={c.contract_id}>
            <span>{c.contract_number} · {c.company}</span>
            <span className="muted">retainage {c.retainage_pct}%</span>
            <span>billed {cents(c.billed_to_date_cents)}</span>
            <strong>{cents(c.cost_to_complete_cents)} to go</strong>
            <span className={`badge ${c.over_budget ? 'error' : 'ok'}`}>
              {c.over_budget
                ? `over budget ${cents(c.variance_cents)}`
                : `within budget${c.variance_cents !== 0 ? ` (${cents(c.variance_cents)})` : ''}`}
            </span>
          </li>
        ))}
      </ul>
    </section>
  )
}

const SEV_LABEL = { error: 'error', warn: 'warning', info: 'info' }

function FindingList({ findings }) {
  if (!findings || findings.length === 0) {
    return <p className="badge ok">Clean — no findings</p>
  }
  return (
    <ul className="findings">
      {findings.map((f, i) => (
        <li key={i} className={`finding sev-${f.severity}`}>
          <div className="finding-head">
            <strong>{f.rule}</strong>
            <span className={`badge sev-${f.severity}`}>{SEV_LABEL[f.severity] || f.severity}</span>
          </div>
          <div>{f.message}</div>
          {f.detail && <div className="muted">{f.detail}</div>}
          {f.suggestion && <div className="suggestion">Suggested fix: {f.suggestion}</div>}
        </li>
      ))}
    </ul>
  )
}

/** Half-up cents rounding, matching the backend engine. */
function retainageCents(total, pct) {
  return Math.round((total * pct) / 100)
}

/** Authenticated file download (CSV/PDF exports). */
async function downloadFile(path, token, onNotice) {
  try {
    const res = await fetch(path, { headers: { Authorization: `Bearer ${token}` } })
    if (!res.ok) throw new Error(`Export failed (${res.status})`)
    const blob = await res.blob()
    const url = URL.createObjectURL(blob)
    const a = document.createElement('a')
    a.href = url
    a.download = path.endsWith('.csv') ? 'audit-report.csv' : 'audit-report.pdf'
    document.body.appendChild(a)
    a.click()
    a.remove()
    URL.revokeObjectURL(url)
  } catch (err) {
    onNotice(err.message)
  }
}

function SharePanel({ token, payAppId, onNotice }) {
  const [link, setLink] = useState(null)
  const [busy, setBusy] = useState(false)

  async function createLink() {
    setBusy(true)
    try {
      const data = await api(`/api/pay-apps/${payAppId}/share`, token, { method: 'POST' })
      setLink({ ...data, url: `${window.location.origin}/share/${data.token}` })
    } catch (err) {
      onNotice(err.message)
    } finally {
      setBusy(false)
    }
  }

  async function copy() {
    try {
      await navigator.clipboard.writeText(link.url)
      onNotice('Share link copied.')
    } catch {
      onNotice('Copy failed — select the link text manually.')
    }
  }

  return (
    <div className="share-panel">
      <button className="btn" disabled={busy} onClick={createLink}>
        {busy ? '…' : link ? 'New share link' : 'Create share link'}
      </button>
      {link && (
        <div className="share-link-row">
          <code className="share-url">{link.url}</code>
          <button className="btn small" onClick={copy}>Copy</button>
          <span className="muted small">Expires {new Date(link.expires_at).toLocaleString()}</span>
        </div>
      )}
      <p className="muted small">
        Read-only report link — no sign-in needed, expires automatically.
      </p>
    </div>
  )
}

/** Unauthenticated read-only report view at /share/<token>. */
function SharedReport({ token }) {
  const [data, setData] = useState(null)
  const [error, setError] = useState('')

  useEffect(() => {
    fetch(`/api/share/${encodeURIComponent(token)}`)
      .then(async (res) => {
        const body = await res.json().catch(() => ({}))
        if (!res.ok) throw new Error(body.detail || `Request failed (${res.status})`)
        setData(body)
      })
      .catch((e) => setError(e.message))
  }, [token])

  if (error) {
    return (
      <main className="auth-page">
        <div className="auth-card">
          <h1>PayApp Auditor</h1>
          <p className="error" role="alert">{error}</p>
          <p className="muted">Share links are read-only and expire — ask the auditor for a fresh one.</p>
        </div>
      </main>
    )
  }
  if (!data) return <main className="auth-page"><p>Loading shared report…</p></main>

  const { pay_app, findings, lines, expires_at } = data
  return (
    <main className="app">
      <header className="topbar">
        <div>
          <strong>PayApp Auditor</strong>
          <span className="badge">Shared report · read-only</span>
        </div>
      </header>
      <h2>{pay_app.pay_app_number}{pay_app.is_final ? <span className="badge"> final</span> : null}</h2>
      <dl className="kv">
        <dt>Period</dt><dd>{pay_app.period_start} → {pay_app.period_end}</dd>
        <dt>Company</dt><dd>{pay_app.company}</dd>
        <dt>Billed to date</dt><dd>{cents(pay_app.billed_to_date_cents)}</dd>
        <dt>Retainage held</dt><dd>{cents(pay_app.retainage_held_cents)}</dd>
        <dt>Net due</dt><dd>{cents(pay_app.net_due_cents)}</dd>
        <dt>Link expires</dt><dd>{new Date(expires_at).toLocaleString()}</dd>
      </dl>
      <h3>Lines</h3>
      <ul className="sov-lines">
        {lines.map((l) => (
          <li key={l.line_number} className="sov-row">
            <div className="sov-main">
              <span className="sov-num">#{l.line_number}</span>
              <span className="sov-desc">{l.description}</span>
            </div>
            <div className="sov-side">
              <span className="muted">budget {cents(l.budget_cents)}</span>
              <strong>billed {cents(l.billed_to_date_cents)}</strong>
            </div>
          </li>
        ))}
      </ul>
      <h3>Findings</h3>
      <FindingList findings={findings} />
    </main>
  )
}

function PayAppDetail({ token, payAppId, canEdit, onNotice, onBack }) {
  const [payApp, setPayApp] = useState(null)
  const [findings, setFindings] = useState(null)
  const [busy, setBusy] = useState(false)

  const load = useCallback(() => {
    api(`/api/pay-apps/${payAppId}`, token)
      .then(setPayApp)
      .catch((e) => onNotice(e.message))
    api(`/api/pay-apps/${payAppId}/findings`, token)
      .then(setFindings)
      .catch((e) => { setFindings([]); onNotice(e.message) })
  }, [token, payAppId, onNotice])
  useEffect(() => { load() }, [load])

  async function runAudit() {
    setBusy(true)
    try {
      const res = await api(`/api/pay-apps/${payAppId}/audit`, token, { method: 'POST' })
      setFindings(res.findings)
    } catch (err) {
      onNotice(err.message)
    } finally {
      setBusy(false)
    }
  }

  if (!payApp) return <p>Loading…</p>

  const billed = payApp.lines.reduce((s, l) => s + l.billed_to_date_cents, 0)
  const held = retainageCents(billed, payApp.retainage_pct)
  const count = findings?.length ?? 0

  return (
    <section>
      <button className="btn" onClick={onBack}>← Back</button>
      <h2>
        {payApp.pay_app_number}
        {payApp.is_final && <span className="badge">final</span>}
      </h2>
      <dl className="kv">
        <dt>Period</dt><dd>{payApp.period_start} → {payApp.period_end}</dd>
        <dt>Company</dt><dd>{payApp.company}</dd>
        <dt>Status</dt><dd>{payApp.status}</dd>
      </dl>

      <div className="waiver-badges">
        {['conditional', 'unconditional'].map((t) => {
          const received = payApp.waivers?.some((w) => w.waiver_type === t && w.received)
          return (
            <span key={t} className={`badge ${received ? 'ok' : (t === 'unconditional' && payApp.is_final ? 'error' : 'warn')}`}>
              {t} {received ? '✓' : 'missing'}
            </span>
          )
        })}
      </div>

      <div className="stat-grid">
        <div className="stat"><span className="muted">Billed to date</span><strong>{cents(billed)}</strong></div>
        <div className="stat"><span className="muted">Retainage held</span><strong>{cents(held)}</strong></div>
        <div className="stat"><span className="muted">Net due</span><strong>{cents(billed - held)}</strong></div>
      </div>

      <h3>Lines</h3>
      <ul className="sov-lines">
        {payApp.lines.map((l) => {
          const over = l.billed_to_date_cents - l.budget_cents
          return (
            <li key={l.line_number} className="sov-row">
              <div className="sov-main">
                <span className="sov-num">#{l.line_number}</span>
                <span className="sov-desc">{l.description}</span>
              </div>
              <div className="sov-side">
                {l.includes_change_order && <span className="badge warn">includes CO</span>}
                <span className="muted">budget {cents(l.budget_cents)}</span>
                <strong>billed {cents(l.billed_to_date_cents)}</strong>
                {over > 0 && <span className="badge error">over by {cents(over)}</span>}
                {l.stored_materials_cents > 0 &&
                  <span className="muted">stored {cents(l.stored_materials_cents)}</span>}
              </div>
            </li>
          )
        })}
      </ul>

      <h3>Audit findings</h3>
      <div className="card-actions">
        <button className="btn" disabled={busy} onClick={runAudit}>
          {busy ? 'Auditing…' : 'Run audit'}
        </button>
        <button className="btn" onClick={() => downloadFile(`/api/pay-apps/${payAppId}/report.csv`, token, onNotice)}>
          Export CSV
        </button>
        <button className="btn" onClick={() => downloadFile(`/api/pay-apps/${payAppId}/report.pdf`, token, onNotice)}>
          Export PDF
        </button>
        {findings === null ? <span className="muted">Findings: …</span>
          : count === 0 ? <span className="badge ok">Clean — no findings</span>
          : <span className="badge warn">{count} finding{count === 1 ? '' : 's'}</span>}
      </div>
      <SharePanel token={token} payAppId={payAppId} onNotice={onNotice} />
      {findings !== null && <FindingList findings={findings} />}
    </section>
  )
}

function Dashboard({ token, user, onLogout }) {
  const [tab, setTab] = useState('projects')
  const [view, setView] = useState(null)  // {type: 'project'|'contract', id}
  const [projects, setProjects] = useState(null)
  const [contracts, setContracts] = useState(null)
  const [payApps, setPayApps] = useState(null)
  const [notice, setNotice] = useState('')
  const [form, setForm] = useState({ name: '', owner_name: '', budget: '' })
  const [busy, setBusy] = useState(false)

  const canEdit = user.role !== 'subcontractor'

  const load = useCallback(() => {
    api('/api/projects', token).then(setProjects).catch((e) => setNotice(e.message))
    api('/api/contracts', token).then(setContracts).catch(() => setContracts([]))
    api('/api/pay-apps', token).then(setPayApps).catch(() => setPayApps([]))
  }, [token])
  useEffect(() => { load() }, [load])

  async function addProject(e) {
    e.preventDefault()
    const budget = dollarsToCents(form.budget || '0')
    if (budget === null || budget < 0) { setNotice('Budget must be a non-negative dollar value.'); return }
    setBusy(true)
    try {
      await api('/api/projects', token, {
        method: 'POST',
        body: JSON.stringify({ name: form.name, owner_name: form.owner_name, budget_cents: budget }),
      })
      setForm({ name: '', owner_name: '', budget: '' })
      load()
    } catch (err) {
      setNotice(err.message)
    } finally {
      setBusy(false)
    }
  }

  const selectedProject = view?.type === 'project' ? projects?.find((p) => p.id === view.id) : null
  const selectedContractId = view?.type === 'contract' ? view.id : null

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

      {notice && <p className="error" role="alert">{notice}</p>}

      <nav className="tabs">
        <button className={tab === 'projects' ? 'tab active' : 'tab'} onClick={() => { setTab('projects'); setView(null) }}>Projects</button>
        <button className={tab === 'contracts' ? 'tab active' : 'tab'} onClick={() => { setTab('contracts'); setView(null) }}>Contracts</button>
        <button className={tab === 'payapps' ? 'tab active' : 'tab'} onClick={() => { setTab('payapps'); setView(null) }}>Pay apps</button>
      </nav>

      {tab === 'projects' && (
        view?.type === 'project' && selectedProject ? (
          <ProjectDetail token={token} project={selectedProject} canEdit={canEdit}
            onNotice={setNotice} onBack={() => setView(null)}
            onOpenContract={(id) => { setTab('contracts'); setView({ type: 'contract', id }); }} />
        ) : (
          <section>
            <h2>Projects{user.role === 'subcontractor' ? '' : ''}</h2>
            {!projects ? <p>Loading…</p> : projects.length === 0 ? <p className="muted">No projects yet.</p> : (
              <ul className="cards">
                {projects.map((p) => (
                  <li key={p.id} className="card">
                    <button className="card-link" onClick={() => setView({ type: 'project', id: p.id })}>
                      <strong>{p.name}</strong>
                      <div className="muted">{p.owner_name} · budget {cents(p.budget_cents)} · {p.status}</div>
                    </button>
                  </li>
                ))}
              </ul>
            )}
            {canEdit && (
              <form className="inline-form" onSubmit={addProject}>
                <label>Name <input required maxLength={200} value={form.name} onChange={(e) => setForm({ ...form, name: e.target.value })} /></label>
                <label>Owner <input maxLength={200} value={form.owner_name} onChange={(e) => setForm({ ...form, owner_name: e.target.value })} /></label>
                <label>Budget $ <input inputMode="decimal" value={form.budget} onChange={(e) => setForm({ ...form, budget: e.target.value })} placeholder="0.00" /></label>
                <button className="btn primary" disabled={busy}>{busy ? '…' : 'Add project'}</button>
              </form>
            )}
          </section>
        )
      )}

      {tab === 'contracts' && (
        selectedContractId ? (
          <ContractDetail token={token} contractId={selectedContractId} canEdit={canEdit}
            onNotice={setNotice} onBack={() => setView(null)} />
        ) : (
          <section>
            <h2>Contracts{user.role === 'subcontractor' ? ' (yours only)' : ''}</h2>
            {!contracts ? <p>Loading…</p> : contracts.length === 0 ? <p className="muted">No contracts yet.</p> : (
              <ul className="cards">
                {contracts.map((c) => (
                  <li key={c.id} className="card">
                    <button className="card-link" onClick={() => setView({ type: 'contract', id: c.id })}>
                      <strong>{c.contract_number}</strong> · <span className="muted">{c.company}</span>
                      <div className="muted">Original {cents(c.original_amount_cents)} · retainage {c.retainage_pct}%</div>
                    </button>
                  </li>
                ))}
              </ul>
            )}
          </section>
        )
      )}

      {tab === 'payapps' && (
        view?.type === 'payapp' ? (
          <PayAppDetail token={token} payAppId={view.id} canEdit={canEdit}
            onNotice={setNotice} onBack={() => setView(null)} />
        ) : (
          <section>
            <h2>Draw requests{user.role === 'subcontractor' ? ' (yours only)' : ''}</h2>
            {!payApps ? <p>Loading…</p> : payApps.length === 0 ? <p className="muted">No pay apps yet.</p> : (
              <ul className="cards">
                {payApps.map((p) => (
                  <li key={p.id} className="card">
                    <button className="card-link" onClick={() => setView({ type: 'payapp', id: p.id })}>
                      <strong>{p.pay_app_number}</strong> · <span className="muted">{p.company}</span>
                      <div className="muted">{p.period_start} → {p.period_end} · status {p.status}</div>
                      {p.is_final && <span className="badge">final</span>}
                    </button>
                  </li>
                ))}
              </ul>
            )}
          </section>
        )
      )}
    </main>
  )
}

function AppMain() {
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
export default function App() {
  // Unauthenticated read-only share route: /share/<token>
  const shareMatch = window.location.pathname.match(/^\/share\/([^/]+)$/)
  if (shareMatch) return <SharedReport token={shareMatch[1]} />
  return <AppMain />
}
