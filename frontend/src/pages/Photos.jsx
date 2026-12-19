import { useEffect, useRef, useState } from 'react'
import { useSearchParams } from 'react-router-dom'
import { useApp } from '../App.jsx'
import { api, faceImg, plural, startDownload, zipUrl } from '../api.js'
import { Empty, PhotoGrid, useSelection } from '../components/common.jsx'

const PAGE = 120

export default function Photos() {
  const { people, openPhoto, version, isAdmin } = useApp()
  const [params, setParams] = useSearchParams()
  const selected = (params.get('person') || '').split(',').filter(Boolean).map(Number)
  const mode = params.get('mode') || 'any'
  const filter = params.get('filter') || ''
  const sort = params.get('sort') || 'date'
  const [q, setQ] = useState(params.get('q') || '')
  const [data, setData] = useState({ total: 0, items: [] })
  const [loading, setLoading] = useState(true)
  const [selecting, setSelecting] = useState(false)
  const picks = useSelection()
  const shown = useRef({ key: '', n: 0 }) // a refresh (after an edit or scan) keeps every photo already loaded on screen

  const set = (k, v) => { const n = new URLSearchParams(params); v ? n.set(k, v) : n.delete(k); setParams(n, { replace: true }) }
  const togglePerson = (id) => set('person', (selected.includes(id) ? selected.filter((x) => x !== id) : [...selected, id]).join(','))

  const query = (offset, limit = PAGE) => {
    const u = new URLSearchParams({ person: selected.join(','), mode, q: params.get('q') || '', filter, sort, offset, limit })
    return api.get(`/api/photos?${u}`)
  }
  useEffect(() => {
    const key = params.toString()
    const keep = shown.current.key === key ? shown.current.n : 0  // same filters: only a refresh
    if (!keep) setLoading(true)
    query(0, Math.max(PAGE, keep))
      .then((d) => { setData(d); shown.current = { key, n: d.items.length } })
      .catch(() => {})
      .finally(() => setLoading(false))
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [params, version])
  useEffect(() => { const t = setTimeout(() => { if (q !== (params.get('q') || '')) set('q', q) }, 300); return () => clearTimeout(t) })

  const zipName = () => {
    const names = people.filter((p) => selected.includes(p.id)).map((p) => p.name)
    return names.length ? names.join(', ') : filter === 'videos' ? 'FamilyFace videos' : 'FamilyFace photos'
  }
  const downloadAll = () => {
    if (data.total > 50 && !window.confirm(`Download all ${data.total} original files as one ZIP? This can be several GB and may take a while.`)) return
    startDownload(zipUrl({ person: selected.join(','), mode, q: params.get('q') || '', filter, name: zipName() }))
  }
  const downloadPicked = () => startDownload(zipUrl({ ids: picks.ids().join(','), name: zipName() }))
  const more = () => query(data.items.length).then((d) => {
    const items = [...data.items, ...d.items]
    shown.current = { key: params.toString(), n: items.length }
    setData({ total: d.total, items })
  })

  return (
    <div className="page">
      <header className="page-head">
        <div><h1>Photos &amp; videos</h1><p className="muted">{loading ? 'Loading…' : filter === 'videos' ? plural(data.total, 'video') : filter === 'photos' ? plural(data.total, 'photo') : `${data.total} photos and videos`}</p></div>
        <div className="toolbar">
          <input className="search" value={q} onChange={(e) => setQ(e.target.value)} placeholder="Search names or file names…" />
          <select value={filter} onChange={(e) => set('filter', e.target.value)}>
            <option value="">Photos and videos</option>
            <option value="photos">Photos only</option>
            <option value="videos">Videos only</option>
            {isAdmin && <option value="needs_review">Has faces to review</option>}
            <option value="group">Group photos (3+ faces)</option>
            <option value="no_faces">No faces</option>
          </select>
          <select value={sort} onChange={(e) => set('sort', e.target.value)}>
            <option value="date">Newest first</option>
            <option value="date_asc">Oldest first</option>
            <option value="name">File name</option>
            <option value="faces">Most faces</option>
          </select>
        </div>
      </header>

      {people.length > 0 && (
        <div className="filter-people">
          {people.map((p) => (
            <button key={p.id} className={`chip ${selected.includes(p.id) ? 'on' : ''}`} onClick={() => togglePerson(p.id)}>
              {p.cover ? <img src={faceImg(p.cover)} alt="" /> : null}{p.name}
            </button>
          ))}
          {selected.length > 0 && (<>
            {selected.length > 1 && (
              <select value={mode} onChange={(e) => set('mode', e.target.value)} className="mode">
                <option value="any">with any of them</option>
                <option value="all">with all of them together</option>
                <option value="only">with only them</option>
              </select>
            )}
            {selected.length === 1 && (
              <select value={mode} onChange={(e) => set('mode', e.target.value)} className="mode">
                <option value="any">all photos of them</option>
                <option value="only">photos of only them</option>
              </select>
            )}
            <button className="link" onClick={() => set('person', '')}>Clear</button>
          </>)}
        </div>
      )}

      {data.total > 0 && (
        <div className={`download-bar ${selecting ? 'active' : ''}`}>
          {!selecting ? (<>
            <span className="muted small">⬇ Download original, full-quality files</span>
            <button className="btn small" onClick={() => setSelecting(true)}>Select photos</button>
            <button className="btn small primary" onClick={downloadAll}>Download all {data.total}</button>
          </>) : (<>
            <span><b>{picks.size}</b> selected</span>
            <button className="link" onClick={() => picks.set(data.items.map((p) => p.id))}>Select all shown ({data.items.length})</button>
            {picks.size > 0 && <button className="link" onClick={picks.clear}>Clear</button>}
            <span className="grow" />
            <button className="btn small primary" disabled={!picks.size} onClick={downloadPicked}>Download {picks.size || ''} selected</button>
            <button className="btn small" onClick={() => { setSelecting(false); picks.clear() }}>Done</button>
          </>)}
        </div>
      )}

      {!loading && data.items.length === 0
        ? <Empty title="No photos here">{selected.length || q || filter ? 'Try removing some filters.' : 'Scan a folder or your Google Drive from the Dashboard.'}</Empty>
        : <PhotoGrid items={data.items} total={data.total} onMore={more} selection={selecting ? picks : null} onOpen={(i) => openPhoto(data.items.map((p) => p.id), i)} />}
    </div>
  )
}
