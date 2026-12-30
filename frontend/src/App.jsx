import { useEffect, useState } from 'react'

export default function App() {
  const [health, setHealth] = useState(null)

  useEffect(() => {
    fetch('/api/health')
      .then((r) => r.json())
      .then(setHealth)
      .catch(() => setHealth({ status: 'error' }))
  }, [])

  return (
    <main style={{ fontFamily: 'system-ui, sans-serif', padding: '1rem' }}>
      <h1>PayApp Auditor</h1>
      <p>
        Subcontractor draw review &amp; lien waiver compliance
      </p>
      <p data-testid="health">
        {health ? `API: ${health.status} · db: ${health.db} · v${health.version}` : 'Checking API…'}
      </p>
    </main>
  )
}
