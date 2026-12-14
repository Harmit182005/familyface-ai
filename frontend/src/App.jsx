import { createContext, useCallback, useContext, useEffect, useRef, useState } from 'react'
import { Navigate, NavLink, Route, Routes } from 'react-router-dom'
import { api, plural } from './api.js'
import Dashboard from './pages/Dashboard.jsx'
import Photos from './pages/Photos.jsx'
import People from './pages/People.jsx'
import Person from './pages/Person.jsx'
import Review from './pages/Review.jsx'
import Admin, { AdminLogin } from './pages/Admin.jsx'
import { PhotoViewer } from './components/PhotoViewer.jsx'

const Ctx = createContext(null)
export const useApp = () => useContext(Ctx)

export default function App() {
  const [auth, setAuth] = useState(null)
  const [isAdmin, setIsAdmin] = useState(false)
  const [family, setFamily] = useState(null) // { required, ok }
  const [job, setJob] = useState(null)
  const [stats, setStats] = useState(null)
  const [people, setPeople] = useState([])
  const [toast, setToast] = useState(null)
  const [viewer, setViewer] = useState(null) // { ids: [...], index }
  const [version, setVersion] = useState(0)  // bump to make pages reload their data
  const wasRunning = useRef(false)

  const notify = useCallback((msg, kind = 'ok') => {
    setToast({ msg, kind, t: Date.now() })
  }, [])
  useEffect(() => {
    if (!toast) return
    const t = setTimeout(() => setToast(null), 4000)
    return () => clearTimeout(t)
  }, [toast])

  const refresh = useCallback(async () => {
    const [s, p] = await Promise.all([api.get('/api/stats'), api.get('/api/people')])
    setStats(s); setPeople(p); setVersion((v) => v + 1)
  }, [])

  const loadAuth = useCallback(() => api.get('/api/auth/status').then(setAuth).catch(() => {}), [])
  const loadFamily = useCallback(() => api.get('/api/viewer/status').then(setFamily).catch(() => {}), [])
  const loadAdmin = useCallback(() => api.get('/api/admin/status').then((a) => setIsAdmin(a.admin)).catch(() => setIsAdmin(false)), [])

  useEffect(() => {
    loadFamily(); loadAuth(); loadAdmin(); refresh().catch(() => {})
    const params = new URLSearchParams(window.location.search)
    if (params.get('restored')) {
      const skipped = Number(params.get('skipped') || 0)
      notify(`Your earlier work was restored from Google Drive (${params.get('restored')} photos already scanned). Press Scan to continue.` +
        (skipped ? ` ${skipped} file${skipped > 1 ? 's' : ''} crashed the server twice and will be skipped (listed as errors).` : ''))
      window.history.replaceState({}, '', window.location.pathname)
    }
    if (params.get('auth_error')) {
      notify('Google sign-in failed: ' + params.get('auth_error'), 'err')
      window.history.replaceState({}, '', window.location.pathname)
    }
  }, [loadFamily, loadAuth, loadAdmin, refresh, notify])

  // poll the background job (scan / Drive sync) — admin only
  useEffect(() => {
    if (!isAdmin) { setJob(null); return }
    let alive = true
    const tick = async () => {
      try {
        const j = await api.get('/api/jobs/current')
        if (!alive) return
        setJob(j)
        if (j.running) {
          api.get('/api/stats').then(setStats).catch(() => {})
        } else if (wasRunning.current) {
          refresh()
          if (j.phase === 'failed') notify(j.message, 'err')
          else if (j.kind === 'scan' && j.result) notify(`Scan finished: ${plural(j.result.faces_found, 'face')} in ${plural(j.result.analysed, 'photo')}`)
          else if (j.kind === 'drive_sync' && j.result) notify(`Drive updated: ${j.result.created} shortcuts added, ${j.result.removed} removed`)
        }
        wasRunning.current = j.running
      } catch (e) {
        // the server restarted and no longer knows this admin session: go back to the login instead of retrying forever
        if (alive && /Admin login required/.test(e.message)) { setIsAdmin(false); notify('Admin session ended. Please log in again.', 'err') }
      }
    }
    tick()
    const iv = setInterval(tick, 1500)
    return () => { alive = false; clearInterval(iv) }
  }, [refresh, notify, isAdmin])

  const openPhoto = useCallback((ids, index) => setViewer({ ids, index }), [])
  const ctx = { auth, loadAuth, isAdmin, loadAdmin, family, loadFamily, job, setJob, stats, people, refresh, notify, openPhoto, version }

  if (family && family.required && !family.ok) {
    return (
      <Ctx.Provider value={ctx}>
        <FamilyGate onDone={async () => { await loadFamily(); await loadAdmin(); await refresh() }} />
        {toast && <div className={`toast ${toast.kind}`} onClick={() => setToast(null)}>{toast.msg}</div>}
      </Ctx.Provider>
    )
  }

  if (auth && auth.login_required && !auth.authenticated) {
    return (
      <div className="login">
        <div className="card login-card">
          <Logo />
          <p>Sign in with an allowed Google account to see the family library.</p>
          <a className="btn primary" href="/api/auth/login">Sign in with Google</a>
        </div>
      </div>
    )
  }

  const review = stats ? stats.suggested + stats.clusters : 0
  return (
    <Ctx.Provider value={ctx}>
      <div className="shell">
        <aside className="side">
          <Logo />
          <nav>
            <NavLink to="/" end>Home</NavLink>
            <NavLink to="/photos">Photos &amp; videos {stats ? <span className="count">{stats.analysed}</span> : null}</NavLink>
            <NavLink to="/people">Family members {stats ? <span className="count">{stats.people}</span> : null}</NavLink>
            {isAdmin && <NavLink to="/review">Review faces {review ? <span className="count hot">{review}</span> : null}</NavLink>}
            <NavLink to="/admin" className="admin-link">{isAdmin ? 'Admin' : 'Admin login'}{isAdmin && <span className="count admin-badge">ON</span>}</NavLink>
          </nav>
          {people.length > 0 && (
            <div className="side-people">
              <div className="side-label">People</div>
              {people.map((p) => (
                <NavLink key={p.id} to={`/people/${p.id}`} className="side-person">
                  {p.cover ? <img src={`/api/faces/${p.cover}/crop`} alt="" /> : <span className="avatar-blank" />}
                  <span className="nm">{p.name}</span><span className="n">{p.photo_count}</span>
                </NavLink>
              ))}
            </div>
          )}
          <div className="side-foot">
            {auth?.user ? <div className="me">{auth.user.picture && <img src={auth.user.picture} alt="" referrerPolicy="no-referrer" />}<span>{auth.user.email}</span></div>
              : <span className="muted">Private family library.</span>}
            {family?.required && !isAdmin && <button className="link small" onClick={async () => { await api.post('/api/viewer/logout'); loadFamily() }}>Lock this device</button>}
          </div>
        </aside>
        <main className="main">
          <JobBar />
          <Routes>
            <Route path="/" element={<Dashboard />} />
            <Route path="/photos" element={<Photos />} />
            <Route path="/people" element={<People />} />
            <Route path="/people/:id" element={<Person />} />
            <Route path="/review" element={isAdmin ? <Review /> : <Navigate to="/admin" replace />} />
            <Route path="/admin" element={<Admin />} />
          </Routes>
        </main>
      </div>
      {viewer && <PhotoViewer {...viewer} onIndex={(i) => setViewer({ ...viewer, index: i })} onClose={() => setViewer(null)} />}
      {toast && <div className={`toast ${toast.kind}`} onClick={() => setToast(null)}>{toast.msg}</div>}
    </Ctx.Provider>
  )
}

function Logo() {
  return (
    <div className="logo">
            <img src="/1797170687686_Gujarati%20Devi%20Temple%20Sticker.png" alt="Navchandi Yagna" style={{ width: '100%', maxWidth: 200, height: 'auto', display: 'block' }} />
    </div>
  )
}

function JobBar() {
  const { job } = useApp()
  if (!job || !job.running) return null
  const pct = job.total ? Math.round((100 * job.done) / job.total) : null
  const eta = job.eta_seconds ? ` · about ${Math.max(1, Math.round(job.eta_seconds / 60))} min left` : ''
  return (
    <div className="jobbar">
      <div className="jobbar-text">
        <b>{job.kind === 'scan' ? 'Scanning photos' : 'Updating Google Drive'}</b>
        <span>{job.phase === 'detecting' ? `${job.done} / ${job.total}${eta}` : job.message}</span>
        <button className="btn small ghost" onClick={() => api.post('/api/jobs/cancel')}>Stop</button>
      </div>
      <div className="progress"><div style={{ width: pct == null ? '30%' : `${pct}%` }} className={pct == null ? 'indet' : ''} /></div>
    </div>
  )
}

function FamilyGate({ onDone }) {
  const [pw, setPw] = useState('')
  const [error, setError] = useState('')
  const [busy, setBusy] = useState(false)
  const [asAdmin, setAsAdmin] = useState(false)
  if (asAdmin) return (
    <div className="login">
      <div>
        <AdminLogin onDone={onDone} />
        <p className="center"><button className="link" onClick={() => setAsAdmin(false)}>← Family password</button></p>
      </div>
    </div>
  )
  const submit = async (e) => {
    e.preventDefault(); setBusy(true); setError('')
    try { await api.post('/api/viewer/login', { password: pw }); await onDone() } catch (err) { setError(err.message); setBusy(false) }
  }
  return (
    <div className="login">
      <form className="card login-card" onSubmit={submit}>
        <Logo />
        <p>This is a private family photo library. Enter the family password to see the photos.</p>
        <input type="password" autoFocus autoComplete="current-password" placeholder="Family password" aria-label="Family password"
          value={pw} onChange={(e) => setPw(e.target.value)} />
        {error && <div className="form-error">{error}</div>}
        <button className="btn primary" disabled={busy || !pw}>{busy ? 'Checking…' : 'Open the library'}</button>
        <p className="small"><button type="button" className="link" onClick={() => setAsAdmin(true)}>Admin login</button></p>
      </form>
    </div>
  )
}
