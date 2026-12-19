import { useCallback, useEffect, useRef, useState } from 'react'
import { useNavigate, useParams } from 'react-router-dom'
import { useApp } from '../App.jsx'
import { api, faceImg, plural, startDownload, zipUrl } from '../api.js'
import { Empty, FaceTile, PersonPicker, PhotoGrid, useSelection } from '../components/common.jsx'

export default function Person() {
  const { id } = useParams()
  const nav = useNavigate()
  const { refresh, notify, openPhoto, version, isAdmin } = useApp()
  const [p, setP] = useState(null)
  const [tab, setTab] = useState('photos')
  const [photos, setPhotos] = useState({ total: 0, items: [] })
  const [faces, setFaces] = useState([])
  const [sugg, setSugg] = useState([])
  const [editing, setEditing] = useState(false)
  const [form, setForm] = useState({ name: '', relation: '' })
  const sel = useSelection()
  const shown = useRef(0) // photos already on screen: a refresh reloads them all instead of dropping back to the first 120
  useEffect(() => { shown.current = 0 }, [id])

  const load = useCallback(async () => {
    try {
      const [person, ph, fs, sg] = await Promise.all([
        api.get(`/api/people/${id}`),
        api.get(`/api/photos?person=${id}&limit=${Math.max(120, shown.current)}`),
        api.get(`/api/people/${id}/faces`),
        isAdmin ? api.get(`/api/review/suggestions?person=${id}`) : Promise.resolve([]),
      ])
      setP(person); setPhotos(ph); setFaces(fs); setSugg(sg); shown.current = ph.items.length
    } catch { nav('/people') }
  }, [id, nav, isAdmin])
  useEffect(() => { load() }, [load, version])
  useEffect(() => { sel.clear() }, [tab, id]) // eslint-disable-line react-hooks/exhaustive-deps
  useEffect(() => { if (!isAdmin) setTab('photos') }, [isAdmin])

  const act = async (fn, msg) => {
    try { await fn(); sel.clear(); await refresh(); if (msg) notify(msg) } catch (e) { notify(e.message, 'err') }
  }
  if (!p) return <div className="page"><p className="muted">Loading…</p></div>

  const save = (e) => { e.preventDefault(); act(() => api.patch(`/api/people/${id}`, form), 'Saved').then(() => setEditing(false)) }
  const remove = () => {
    if (window.confirm(`Remove ${p.name}? Their faces become unknown again. Photos are not deleted.`))
      act(() => api.del(`/api/people/${id}`), `Removed ${p.name}`).then(() => nav('/people'))
  }
  const merge = (target) => {
    if (window.confirm(`Merge ${p.name} into ${target.name}? All of ${p.name}'s faces will belong to ${target.name}.`))
      act(() => api.post(`/api/people/${id}/merge`, { into: target.person_id }), 'Merged').then(() => nav(`/people/${target.person_id}`))
  }
  const more = () => api.get(`/api/photos?person=${id}&limit=120&offset=${photos.items.length}`)
    .then((d) => { const items = [...photos.items, ...d.items]; shown.current = items.length; setPhotos({ total: d.total, items }) })
  const openFace = (f) => openPhoto([f.photo_id], 0)

  return (
    <div className="page">
      <header className="person-head">
        {p.cover ? <img className="cover" src={faceImg(p.cover)} alt="" /> : <div className="avatar-blank cover" />}
        {!editing || !isAdmin ? (
          <div className="ph-body">
            <h1>{p.name}</h1>
            <p className="muted">{p.relation ? `${p.relation} · ` : ''}{plural(p.photo_count, 'photo')}{isAdmin ? ` · ${plural(p.confirmed_count, 'face')} verified` : ''}</p>
            <div className="row">
              {isAdmin && <button className="btn small" onClick={() => { setForm({ name: p.name, relation: p.relation || '' }); setEditing(true) }}>Edit</button>}
              <button className="btn small primary" disabled={!photos.total} onClick={() => startDownload(zipUrl({ person: id, name: `${p.name} - photos` }))}>⬇ Download {photos.total === 1 ? 'the photo' : `all ${photos.total} photos`}</button>
              <button className="btn small" onClick={() => nav(`/photos?person=${id}`)}>Filter with others</button>
              {isAdmin && <div className="merge"><PersonPicker compact placeholder="Merge into…" exclude={[p.id]} onPick={(t) => t.person_id ? merge(t) : notify('Pick an existing person to merge into', 'err')} /></div>}
              {isAdmin && <button className="btn small danger ghost" onClick={remove}>Remove person</button>}
            </div>
          </div>
        ) : (
          <form className="ph-body edit" onSubmit={save}>
            <input value={form.name} onChange={(e) => setForm({ ...form, name: e.target.value })} placeholder="Name" />
            <input value={form.relation} onChange={(e) => setForm({ ...form, relation: e.target.value })} placeholder="Relation (e.g. Grandma, Cousin)" />
            <div className="row"><button className="btn primary">Save</button><button type="button" className="btn" onClick={() => setEditing(false)}>Cancel</button></div>
          </form>
        )}
      </header>

      <div className="tabs">
        <button className={tab === 'photos' ? 'on' : ''} onClick={() => setTab('photos')}>Photos <span>{photos.total}</span></button>
        {isAdmin && <button className={tab === 'faces' ? 'on' : ''} onClick={() => setTab('faces')}>Faces <span>{faces.length}</span></button>}
        {isAdmin && <button className={tab === 'check' ? 'on' : ''} onClick={() => setTab('check')}>Needs check <span className={sugg.length ? 'hot' : ''}>{sugg.length}</span></button>}
      </div>

      {tab === 'photos' && (photos.items.length
        ? <PhotoGrid items={photos.items} total={photos.total} onMore={more} onOpen={(i) => openPhoto(photos.items.map((x) => x.id), i)} />
        : <Empty title="No photos yet">{isAdmin ? 'Confirm some matches in “Needs check”, or name more faces in Review.' : ''}</Empty>)}

      {tab === 'faces' && (<>
        <p className="muted small">Every face recognised as {p.name}. Select wrong ones and remove them — FamilyFace learns from it.{' '}
          <span className="conf ok">✓</span> = verified by you.</p>
        <SelBar sel={sel} all={faces.map((f) => f.id)}>
          <button className="btn small" onClick={() => act(() => api.post('/api/faces/reject', { face_ids: sel.ids() }), 'Removed')}>Not {p.name}</button>
          <div className="picker-inline"><PersonPicker compact placeholder="Move to…" exclude={[p.id]} onPick={(t) => act(() => api.post('/api/faces/assign', { face_ids: sel.ids(), ...t }), `Moved to ${t.name}`)} /></div>
          {sel.size === 1 && <button className="btn small" onClick={() => act(() => api.patch(`/api/people/${id}`, { cover_face_id: sel.ids()[0] }), 'Profile photo updated')}>Use as profile photo</button>}
        </SelBar>
        <div className="face-grid">
          {faces.map((f) => <FaceTile key={f.id} face={f} selected={sel.has(f.id)} onToggle={() => sel.toggle(f.id)} onOpen={() => openFace(f)} />)}
        </div>
      </>)}

      {tab === 'check' && (sugg.length === 0
        ? <Empty title="Nothing to check">All matches for {p.name} are confident.</Empty>
        : (<>
          <p className="muted small">These faces look like {p.name}, but FamilyFace isn't sure. Select the ones that are really {p.name} and confirm, or reject the rest.</p>
          <SelBar sel={sel} all={sugg.map((f) => f.id)}>
            <button className="btn small primary" onClick={() => act(() => api.post('/api/faces/confirm', { face_ids: sel.ids() }), 'Confirmed')}>Yes, it's {p.name}</button>
            <button className="btn small" onClick={() => act(() => api.post('/api/faces/reject', { face_ids: sel.ids() }), 'Rejected')}>Not {p.name}</button>
          </SelBar>
          <div className="face-grid">
            {sugg.map((f) => <FaceTile key={f.id} face={f} selected={sel.has(f.id)} onToggle={() => sel.toggle(f.id)} onOpen={() => openFace(f)} />)}
          </div>
        </>))}
    </div>
  )
}

export function SelBar({ sel, all, children }) {
  return (
    <div className={`selbar ${sel.size ? 'active' : ''}`}>
      <span>{sel.size ? `${sel.size} selected` : 'Click faces to select'}</span>
      <button className="link" onClick={() => (sel.size === all.length ? sel.clear() : sel.set(all))}>{sel.size === all.length && all.length ? 'Select none' : 'Select all'}</button>
      {sel.size > 0 && <div className="selbar-actions">{children}</div>}
    </div>
  )
}
