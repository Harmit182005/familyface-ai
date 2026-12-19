import { useEffect, useState } from 'react'
import { Link, useNavigate } from 'react-router-dom'
import { useApp } from '../App.jsx'
import { api, plural } from '../api.js'

export default function Admin() {
  const { isAdmin } = useApp()
  return isAdmin ? <AdminPanel /> : <AdminLogin />
}

export function AdminLogin({ onDone }) {
  const { loadAdmin, notify } = useApp()
  const [form, setForm] = useState({ username: '', password: '' })
  const [error, setError] = useState('')
  const [busy, setBusy] = useState(false)
  const submit = async (e) => {
    e.preventDefault(); setBusy(true); setError('')
    try { await api.post('/api/admin/login', form); await loadAdmin(); if (onDone) await onDone(); notify('Welcome, admin') } catch (err) { setError(err.message) }
    setBusy(false)
  }
  return (
    <div className="page">
      <form className="card admin-login" onSubmit={submit}>
        <div className="lock">🔒</div>
        <h1>Admin login</h1>
        <p className="muted">Scanning, Google Drive, privacy settings and face review are only available to the admin.</p>
        <label className="label" htmlFor="admin-id">ID</label>
        <input id="admin-id" autoComplete="username" autoFocus value={form.username} onChange={(e) => setForm({ ...form, username: e.target.value })} />
        <label className="label" htmlFor="admin-pw">Password</label>
        <input id="admin-pw" type="password" autoComplete="current-password" value={form.password} onChange={(e) => setForm({ ...form, password: e.target.value })} />
        {error && <div className="form-error">{error}</div>}
        <button className="btn primary" disabled={busy || !form.username || !form.password}>{busy ? 'Checking…' : 'Log in'}</button>
      </form>
    </div>
  )
}

function AdminPanel() {
  const { auth, loadAuth, stats, job, setJob, notify, refresh, loadAdmin } = useApp()
  const nav = useNavigate()
  const [settings, setSettings] = useState(null)
  const [local, setLocal] = useState('')
  const [driveFolder, setDriveFolder] = useState('')

  useEffect(() => {
    api.get('/api/settings').then((s) => { setSettings(s); setLocal(s.local_folder || ''); setDriveFolder(s.drive_folder && s.drive_folder !== 'root' ? s.drive_folder : '') })
  }, [])

  const busy = job?.running
  const run = async (fn, okMsg) => {
    try { const r = await fn(); if (okMsg) notify(okMsg); return r } catch (e) { notify(e.message, 'err') }
  }
  const scanLocal = () => run(async () => {
    setSettings(await api.post('/api/settings', { local_folder: local }))
    setJob(await api.post('/api/scan', { source: 'local' }))
  })
  const rescanAll = (source) => {
    if (!window.confirm('Re-analyse every photo from scratch? Previews and faces are rebuilt from the current files. Names you gave and faces you ignored are kept. This takes a few minutes.')) return
    run(async () => {
      if (source === 'local') setSettings(await api.post('/api/settings', { local_folder: local }))
      setJob(await api.post('/api/scan', { source, full: true }))
    })
  }
  const scanDrive = () => run(async () => {
    setSettings(await api.post('/api/settings', { drive_folder: driveFolder }))
    setJob(await api.post('/api/scan', { source: 'drive' }))
  })
  const syncDrive = () => run(async () => setJob(await api.post('/api/drive/sync')))
  const disconnect = () => run(async () => { await api.post('/api/auth/logout'); loadAuth() }, 'Google account disconnected')
  const wipe = (what) => {
    const msg = what === 'faces'
      ? 'Delete all face data, names and matches? Photos stay indexed and will be re-analysed on the next scan. This cannot be undone.'
      : 'Delete everything FamilyFace AI has stored (index, previews, faces, names)? Your original photos are not touched. This cannot be undone.'
    if (window.confirm(msg)) run(async () => { await api.del(`/api/data/${what}`); refresh() }, 'Deleted')
  }
  const logout = async () => { await api.post('/api/admin/logout'); await loadAdmin(); nav('/') }
  const s = stats || {}
  const review = (s.suggested || 0) + (s.clusters || 0)
  return (
    <div className="page">
      <header className="page-head">
        <div>
          <h1>Admin</h1>
          <p className="muted">Manage photo sources, review faces and privacy. Only you can see this page.</p>
        </div>
        <button className="btn" onClick={logout}>Log out</button>
      </header>

      <FamilyAccess />
      {auth?.connected && <KeepDrive />}

      <section className="card review-card">
        <div>
          <h2>Review faces</h2>
          <p className="muted">{review ? `${plural(s.clusters, 'unnamed group')} and ${plural(s.suggested, 'uncertain match', 'uncertain matches')} waiting.` : 'Nothing is waiting for review.'} {s.unknown ? `${plural(s.unknown, 'face')} still unknown.` : ''}</p>
        </div>
        <Link className="btn primary" to="/review">Open review{review ? ` (${review})` : ''}</Link>
      </section>

      <div className="two-col">
        <section className="card">
          <div className="card-head"><h2>Google Drive</h2>{auth?.connected && <span className="pill confirmed">Connected</span>}</div>
          {!auth?.drive_configured ? (
            <p className="muted">Google sign-in is not set up yet. Add a <code>client_secret.json</code> from Google Cloud Console to the backend folder and restart (see the README).</p>
          ) : !auth?.connected ? (<>
            <p className="muted">Sign in to scan photos straight from your Drive. Nothing is downloaded to keep: photos are read once to find faces, and person folders in Drive contain shortcuts, not copies.</p>
            <a className="btn primary" href="/api/auth/login"><GoogleG /> Connect Google Drive</a>
          </>) : (<>
            <p className="muted small">Signed in as <b>{auth.user?.email}</b> · <button className="link" onClick={disconnect}>Disconnect</button></p>
            <label className="label">Folder to scan (link or ID — leave empty for all of My Drive)</label>
            <input value={driveFolder} onChange={(e) => setDriveFolder(e.target.value)} placeholder="https://drive.google.com/drive/folders/…" />
            {settings?.drive_folder_name && <div className="muted small">Current: {settings.drive_folder_name}</div>}
            <div className="row">
              <button className="btn primary" disabled={busy} onClick={scanDrive}>Scan Drive photos</button>
              <button className="btn" disabled={busy} onClick={() => rescanAll('drive')}>Re-analyse all</button>
              <button className="btn" disabled={busy || !s.people} onClick={syncDrive} title="Create a folder per person with shortcuts to their photos">Update person folders in Drive</button>
            </div>
            {settings?.drive_output_folder_id && (
              <a className="small" href={`https://drive.google.com/drive/folders/${settings.drive_output_folder_id}`} target="_blank" rel="noreferrer">Open “FamilyFace AI” folder in Drive ↗</a>
            )}
          </>)}
        </section>

        <section className="card">
          <div className="card-head"><h2>Folder on this computer</h2></div>
          <p className="muted">Scan a folder of photos on this computer — useful for testing, or for photos not in Drive.</p>
          <label className="label">Folder path</label>
          <input value={local} onChange={(e) => setLocal(e.target.value)} placeholder="/Users/you/Pictures/Family" />
          <div className="row">
            <button className="btn primary" disabled={busy || !local.trim()} onClick={scanLocal}>Scan folder</button>
            <button className="btn" disabled={busy || !local.trim()} onClick={() => rescanAll('local')} title="Rebuild previews and faces for every photo; your names are kept">Re-analyse all photos</button>
          </div>
          <p className="muted small">“Scan folder” adds new photos and removes deleted ones. “Re-analyse all photos” rebuilds everything and keeps your names.</p>
        </section>
      </div>

      <section className="card privacy">
        <div className="card-head"><h2>Privacy</h2></div>
        <p className="muted">Face detection and recognition run entirely on this computer with open-source models (OpenCV YuNet + SFace). Face data is stored only in the local database and is never sent to Google or any other service. You can delete it at any time.</p>
        <div className="row">
          <button className="btn danger ghost" disabled={busy} onClick={() => wipe('faces')}>Delete all face data</button>
          <button className="btn danger ghost" disabled={busy} onClick={() => wipe('all')}>Delete everything</button>
        </div>
      </section>
    </div>
  )
}

function FamilyAccess() {
  const { family, loadFamily, notify } = useApp()
  const [pw, setPw] = useState('')
  const on = family?.required
  const save = async (password) => {
    try {
      await api.post('/api/admin/family-password', { password })
      setPw(''); await loadFamily()
      notify(password ? 'Family password saved. Everyone has to enter the new one.' : 'Family password turned off: anyone with the link can view.')
    } catch (e) { notify(e.message, 'err') }
  }
  return (
    <section className="card family-card">
      <div className="card-head"><h2>Family access</h2><span className={`pill ${on ? 'confirmed' : 'suggested'}`}>{on ? 'Password on' : 'Open to anyone with the link'}</span></div>
      <p className="muted">{on
        ? 'Visitors must enter the family password before they can see or download any photo. Changing it logs everyone out.'
        : 'Anyone who has the website link can see and download every photo. Set a family password before putting the site online.'}</p>
      <form className="row" onSubmit={(e) => { e.preventDefault(); save(pw) }}>
        <input className="grow" type="password" autoComplete="new-password" value={pw} onChange={(e) => setPw(e.target.value)} placeholder={on ? 'New family password' : 'Choose a family password'} />
        <button className="btn primary" disabled={pw.length < 6}>{on ? 'Change' : 'Turn on'}</button>
        {on && <button type="button" className="btn ghost danger" onClick={() => window.confirm('Turn off the family password? Anyone with the link will see all photos.') && save(null)}>Turn off</button>}
      </form>
    </section>
  )
}

/** Hosts with no disk (Render's free plan) forget the Google sign-in at every restart. Saving it as an environment
 *  variable lets the server reconnect and restore the library from the Drive backup by itself. */
function KeepDrive() {
  const { notify } = useApp()
  const [info, setInfo] = useState(null)
  const [show, setShow] = useState(false)
  useEffect(() => { api.get('/api/admin/google-token').then(setInfo).catch(() => {}) }, [])
  if (!info?.token) return null
  const copy = () => navigator.clipboard.writeText(info.token).then(() => notify('Copied. Paste it into your host as FAMILYFACE_GOOGLE_TOKEN.'), () => setShow(true))
  return (
    <section className="card">
      <div className="card-head"><h2>Stay connected after restarts</h2>{info.from_env && <span className="pill confirmed">Set up</span>}</div>
      <p className="muted">{info.from_env
        ? 'The server reconnects to Google Drive by itself after a restart and loads your library from the Drive backup. If you disconnect Google, update the value below in your host settings.'
        : 'On hosts that wipe their disk on restart (like Render\'s free plan), add an environment variable named FAMILYFACE_GOOGLE_TOKEN with this value. The server then reconnects to Drive and restores every photo and name by itself after each restart. Keep it secret: it gives access to your Drive.'}</p>
      <div className="row">
        <button className="btn small" onClick={copy}>Copy value</button>
        <button className="btn small ghost" onClick={() => setShow(!show)}>{show ? 'Hide' : 'Show'}</button>
      </div>
      {show && <textarea readOnly rows={4} style={{ width: '100%', fontFamily: 'monospace', fontSize: 12 }} value={info.token} onFocus={(e) => e.target.select()} />}
    </section>
  )
}

function GoogleG() {
  return <svg width="16" height="16" viewBox="0 0 48 48" style={{ marginRight: 8, verticalAlign: '-3px' }}><path fill="#FFC107" d="M43.6 20.5H42V20H24v8h11.3C33.7 32.7 29.2 36 24 36c-6.6 0-12-5.4-12-12s5.4-12 12-12c3.1 0 5.8 1.2 7.9 3.1l5.7-5.7C34 6.1 29.3 4 24 4 12.9 4 4 12.9 4 24s8.9 20 20 20 20-8.9 20-20c0-1.3-.1-2.4-.4-3.5z" /><path fill="#FF3D00" d="m6.3 14.7 6.6 4.8C14.7 15.1 19 12 24 12c3.1 0 5.8 1.2 7.9 3.1l5.7-5.7C34 6.1 29.3 4 24 4 16.3 4 9.7 8.3 6.3 14.7z" /><path fill="#4CAF50" d="M24 44c5.2 0 9.9-2 13.4-5.2l-6.2-5.2C29.2 35.1 26.7 36 24 36c-5.2 0-9.6-3.3-11.3-8l-6.5 5C9.5 39.6 16.2 44 24 44z" /><path fill="#1976D2" d="M43.6 20.5H42V20H24v8h11.3c-.8 2.2-2.2 4.2-4.1 5.6l6.2 5.2C37 39.2 44 34 44 24c0-1.3-.1-2.4-.4-3.5z" /></svg>
}
