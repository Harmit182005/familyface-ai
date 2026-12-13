import { useCallback, useEffect, useState } from 'react'
import { useSearchParams } from 'react-router-dom'
import { useApp } from '../App.jsx'
import { api, faceImg, plural } from '../api.js'
import { Empty, FaceTile, PersonPicker, useSelection } from '../components/common.jsx'
import { SelBar } from './Person.jsx'

export default function Review() {
  const { stats } = useApp()
  const [params, setParams] = useSearchParams()
  const tab = params.get('tab') || 'groups'
  const setTab = (t) => setParams({ tab: t }, { replace: true })
  const { refresh, notify } = useApp()
  const [busy, setBusy] = useState(false)
  const regroup = async () => {
    setBusy(true)
    try { const r = await api.post('/api/recognize'); await refresh(); notify(`${r.clusters} groups, ${r.suggested} matches to check`) } catch (e) { notify(e.message, 'err') }
    setBusy(false)
  }
  return (
    <div className="page">
      <header className="page-head">
        <div><h1>Review faces</h1><p className="muted">Name each group once — FamilyFace then recognises that person in all other photos. Uncertain matches wait here for your OK.</p></div>
        <button className="btn" disabled={busy} onClick={regroup} title="Re-match every face and rebuild the groups of unknown faces">{busy ? 'Regrouping…' : 'Regroup faces'}</button>
      </header>
      <div className="tabs">
        <button className={tab === 'groups' ? 'on' : ''} onClick={() => setTab('groups')}>Unnamed groups <span className={stats?.clusters ? 'hot' : ''}>{stats?.clusters ?? ''}</span></button>
        <button className={tab === 'check' ? 'on' : ''} onClick={() => setTab('check')}>Check matches <span className={stats?.suggested ? 'hot' : ''}>{stats?.suggested ?? ''}</span></button>
        <button className={tab === 'single' ? 'on' : ''} onClick={() => setTab('single')}>Other unknown faces</button>
      </div>
      {tab === 'groups' && <Groups />}
      {tab === 'check' && <Check />}
      {tab === 'single' && <Singles />}
    </div>
  )
}

function useAct() {
  const { refresh, notify } = useApp()
  return async (fn, msg) => {
    try { const r = await fn(); await refresh(); if (msg) notify(typeof msg === 'function' ? msg(r) : msg); return r } catch (e) { notify(e.message, 'err') }
  }
}

function Groups() {
  const { version } = useApp()
  const [data, setData] = useState(null)
  const [open, setOpen] = useState(null)
  const act = useAct()
  const load = useCallback(() => api.get('/api/clusters?limit=80').then(setData), [])
  useEffect(() => { load() }, [load, version])
  if (!data) return <p className="muted">Loading…</p>
  if (!data.clusters.length) return <Empty title="No unnamed groups">Every repeated face has a name. Check “Other unknown faces” for people who appear only once.</Empty>
  const name = (c, p) => act(() => api.post(`/api/clusters/${c.id}/assign`, p), (r) => `${plural(r.assigned, 'face')} tagged as ${p.name}`)
  return (<>
    <div className="cluster-grid">
      {data.clusters.map((c) => (
        <div key={c.id} className="card cluster">
          <div className="cluster-faces" onClick={() => setOpen(c)}>
            {c.faces.map((f) => <img key={f} src={faceImg(f)} alt="" loading="lazy" />)}
          </div>
          <div className="cluster-meta">
            <span><b>{plural(c.size, 'face')}</b> in {plural(c.photos, 'photo')}</span>
            <button className="link" onClick={() => setOpen(c)}>Check all</button>
          </div>
          <PersonPicker onPick={(p) => name(c, p)} />
          <button className="btn ghost small" onClick={() => act(() => api.post(`/api/clusters/${c.id}/ignore`), 'Group ignored')}>Not family / ignore</button>
        </div>
      ))}
    </div>
    {open && <ClusterModal cluster={open} onClose={() => setOpen(null)} onDone={() => { setOpen(null); load() }} />}
  </>)
}

function ClusterModal({ cluster, onClose, onDone }) {
  const { openPhoto } = useApp()
  const [faces, setFaces] = useState([])
  const sel = useSelection()
  const act = useAct()
  useEffect(() => {
    api.get(`/api/clusters/${cluster.id}`).then((d) => { setFaces(d.faces); sel.set(d.faces.map((f) => f.id)) })
  }, [cluster.id]) // eslint-disable-line react-hooks/exhaustive-deps
  const excluded = faces.filter((f) => !sel.has(f.id)).map((f) => f.id)
  return (
    <div className="modal" onClick={onClose}>
      <div className="modal-inner" onClick={(e) => e.stopPropagation()}>
        <div className="modal-head">
          <h2>{plural(faces.length, 'face')} in this group</h2>
          <button className="close" onClick={onClose}>✕</button>
        </div>
        <p className="muted small">Unselect any face that is someone else, then enter the name. Unselected faces stay unknown.</p>
        <div className="row">
          <div className="grow"><PersonPicker autoFocus placeholder={`Name these ${sel.size} faces…`}
            onPick={(p) => act(() => api.post(`/api/clusters/${cluster.id}/assign`, { ...p, exclude_face_ids: excluded }), (r) => `${plural(r.assigned, 'face')} tagged as ${p.name}`).then(onDone)} /></div>
          {excluded.length > 0 && <span className="muted small">{excluded.length} left out</span>}
        </div>
        <div className="face-grid">
          {faces.map((f) => <FaceTile key={f.id} face={f} selected={sel.has(f.id)} onToggle={() => sel.toggle(f.id)} onOpen={() => openPhoto([f.photo_id], 0)} />)}
        </div>
      </div>
    </div>
  )
}

function Check() {
  const { version } = useApp()
  const [items, setItems] = useState(null)
  const sel = useSelection()
  const act = useAct()
  const { openPhoto } = useApp()
  useEffect(() => { api.get('/api/review/suggestions?limit=500').then(setItems) }, [version])
  if (!items) return <p className="muted">Loading…</p>
  if (!items.length) return <Empty title="Nothing to check">There are no uncertain matches right now.</Empty>
  const groups = {}
  items.forEach((f) => { (groups[f.person_id] ||= { name: f.person_name, id: f.person_id, faces: [] }).faces.push(f) })
  const run = (url, msg) => act(() => api.post(url, { face_ids: sel.ids() }), msg).then(() => sel.clear())
  return (<>
    <SelBar sel={sel} all={items.map((f) => f.id)}>
      <button className="btn small primary" onClick={() => run('/api/faces/confirm', 'Confirmed')}>Confirm selected</button>
      <button className="btn small" onClick={() => run('/api/faces/reject', 'Rejected')}>Reject selected</button>
    </SelBar>
    {Object.values(groups).map((g) => (
      <section key={g.id} className="check-group">
        <div className="check-head">
          <h3>Is this {g.name}?</h3>
          <span className="muted small">{plural(g.faces.length, 'face')}</span>
          <button className="btn small primary" onClick={() => act(() => api.post('/api/faces/confirm', { face_ids: g.faces.filter((f) => !sel.size || sel.has(f.id)).map((f) => f.id) }), 'Confirmed').then(() => sel.clear())}>
            {sel.size && g.faces.some((f) => sel.has(f.id)) ? 'Confirm selected' : `All are ${g.name}`}
          </button>
        </div>
        <div className="face-grid">
          {g.faces.map((f) => (
            <FaceTile key={f.id} face={f} selected={sel.has(f.id)} onToggle={() => sel.toggle(f.id)} onOpen={() => openPhoto([f.photo_id], 0)}>
              <div className="tile-actions">
                <button title={`Yes, ${g.name}`} onClick={() => act(() => api.post('/api/faces/confirm', { face_ids: [f.id] }))}>✓</button>
                <button title={`Not ${g.name}`} onClick={() => act(() => api.post('/api/faces/reject', { face_ids: [f.id] }))}>✕</button>
              </div>
            </FaceTile>
          ))}
        </div>
      </section>
    ))}
  </>)
}

function Singles() {
  const { version, openPhoto } = useApp()
  const [faces, setFaces] = useState(null)
  const sel = useSelection()
  const act = useAct()
  useEffect(() => { api.get('/api/review/unclustered?limit=400').then(setFaces) }, [version])
  if (!faces) return <p className="muted">Loading…</p>
  if (!faces.length) return <Empty title="No other unknown faces">Nice — everyone found has been named or grouped.</Empty>
  return (<>
    <p className="muted small">Faces that appear only once or don't look like anyone else yet. Select faces of the same person and name them, or ignore strangers in the background.</p>
    <SelBar sel={sel} all={faces.map((f) => f.id)}>
      <div className="picker-inline"><PersonPicker compact placeholder="Name selected…" onPick={(p) => act(() => api.post('/api/faces/assign', { face_ids: sel.ids(), ...p }), `Tagged ${p.name}`).then(() => sel.clear())} /></div>
      <button className="btn small" onClick={() => act(() => api.post('/api/faces/ignore', { face_ids: sel.ids() }), 'Ignored').then(() => sel.clear())}>Ignore selected</button>
    </SelBar>
    <div className="face-grid">
      {faces.map((f) => <FaceTile key={f.id} face={f} selected={sel.has(f.id)} onToggle={() => sel.toggle(f.id)} onOpen={() => openPhoto([f.photo_id], 0)} />)}
    </div>
  </>)
}
