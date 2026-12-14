import { useCallback, useEffect, useState } from 'react'
import { Link } from 'react-router-dom'
import { useApp } from '../App.jsx'
import { api, downloadUrl, faceImg, original, preview } from '../api.js'
import { Confidence, PersonPicker } from './common.jsx'

const STATUS = { confirmed: 'Verified', auto: 'Recognised', suggested: 'Needs check', unknown: 'Unknown', ignored: 'Ignored' }

export function PhotoViewer({ ids, index, onIndex, onClose }) {
  const { refresh, notify, isAdmin } = useApp()
  const [photo, setPhoto] = useState(null)
  const [sel, setSel] = useState(null)
  const [showIgnored, setShowIgnored] = useState(false)
  const id = ids[index]

  // while a photo is open the page footer is hidden (see index.html)
  useEffect(() => {
    document.body.classList.add('viewer-open')
    return () => document.body.classList.remove('viewer-open')
  }, [])

  const load = useCallback(() => api.get(`/api/photos/${id}`).then(setPhoto), [id])
  useEffect(() => { setPhoto(null); setSel(null); load() }, [load])

  useEffect(() => {
    const key = (e) => {
      if (e.target.tagName === 'INPUT') return
      if (e.key === 'Escape') onClose()
      if (e.key === 'ArrowRight' && index < ids.length - 1) onIndex(index + 1)
      if (e.key === 'ArrowLeft' && index > 0) onIndex(index - 1)
    }
    window.addEventListener('keydown', key)
    return () => window.removeEventListener('keydown', key)
  }, [index, ids.length, onIndex, onClose])

  const act = async (fn, msg) => {
    try { await fn(); await load(); refresh(); if (msg) notify(msg) } catch (e) { notify(e.message, 'err') }
  }
  // visitors only see who was recognised; unknown / uncertain / ignored faces are for the admin to review
  const faces = photo ? photo.faces.filter((f) => isAdmin
    ? (showIgnored || f.status !== 'ignored')
    : f.person_id && (f.status === 'confirmed' || f.status === 'auto')) : []
  const face = isAdmin ? photo?.faces.find((f) => f.id === sel) : null
  const video = (photo?.mime || '').startsWith('video/')

  return (
    <div className="viewer" onClick={onClose}>
      <div className="viewer-inner" onClick={(e) => e.stopPropagation()}>
        <div className="viewer-stage">
          {index > 0 && <button className="nav prev" onClick={() => onIndex(index - 1)}>‹</button>}
          {photo && (
            <div className="viewer-img">
              {video
                ? <video key={photo.id} src={original(photo.id, photo.analysed_at)} poster={preview(photo.id, photo.analysed_at)} controls autoPlay playsInline />
                : <img src={preview(photo.id, photo.analysed_at)} alt={photo.name} />}
              {!video && faces.map((f) => (
                <button key={f.id} className={`fbox ${f.status} ${sel === f.id ? 'sel' : ''}`}
                  style={{ left: `${f.x * 100}%`, top: `${f.y * 100}%`, width: `${f.w * 100}%`, height: `${f.h * 100}%` }}
                  onClick={() => isAdmin && setSel(f.id === sel ? null : f.id)}>
                  <span>{f.person_name ? `${f.person_name}${f.status === 'suggested' ? '?' : ''}` : 'Who?'}</span>
                </button>
              ))}
            </div>
          )}
          {index < ids.length - 1 && <button className="nav next" onClick={() => onIndex(index + 1)}>›</button>}
        </div>
        <aside className="viewer-side">
          <button className="close" onClick={onClose}>✕</button>
          {photo && <>
            <h3 title={photo.name}>{photo.name}</h3>
            <div className="muted small">
              {photo.taken_at ? new Date(photo.taken_at).toLocaleString() : 'No date'} · {photo.width}×{photo.height}
              {photo.folder ? <> · {photo.folder}</> : null}
            </div>
            <div className="viewer-links">
              <a className="btn small primary" href={downloadUrl(photo.id)} download>⬇ Download original</a>
              <a className="btn small" href={original(photo.id, photo.analysed_at)} target="_blank" rel="noreferrer">{video ? 'Open video' : 'Open'}</a>
              {photo.drive_url && <a className="btn small" href={photo.drive_url} target="_blank" rel="noreferrer">View in Drive</a>}
            </div>

            {!face && <>
              {isAdmin
                ? <h4>{faces.length} {faces.length === 1 ? 'face' : 'faces'} <span className="muted small">— click a face to correct it</span></h4>
                : <h4>{faces.length ? `In this ${video ? 'video' : 'photo'}` : 'No family members recognised yet'}</h4>}
              <div className="face-list">
                {faces.map((f) => isAdmin ? (
                  <button key={f.id} className={`face-row ${f.status}`} onClick={() => setSel(f.id)}>
                    <img src={faceImg(f.id)} alt="" />
                    <span className="nm">{f.person_name || 'Unknown'}<small>{f.person_name ? STATUS[f.status] : 'Click to name'}</small></span>
                    <Confidence value={f.confidence} status={f.status} />
                  </button>
                ) : (
                  <Link key={f.id} to={`/people/${f.person_id}`} className="face-row" onClick={onClose}>
                    <img src={faceImg(f.id)} alt="" />
                    <span className="nm">{f.person_name}<small>See all their photos</small></span>
                  </Link>
                ))}
              </div>
              {isAdmin && photo.faces.some((f) => f.status === 'ignored') &&
                <label className="small muted chk"><input type="checkbox" checked={showIgnored} onChange={(e) => setShowIgnored(e.target.checked)} /> Show ignored faces</label>}
            </>}

            {face && (
              <div className="face-edit">
                <button className="link" onClick={() => setSel(null)}>← all faces</button>
                <img className="big-face" src={faceImg(face.id)} alt="" />
                <div className="face-who">
                  {face.person_name
                    ? <Link to={`/people/${face.person_id}`} onClick={onClose}>{face.person_name}</Link>
                    : <b>Unknown person</b>}
                  <span className={`pill ${face.status}`}>{STATUS[face.status]}</span>
                  <Confidence value={face.confidence} status={face.status} />
                </div>
                {face.person_id && face.status !== 'confirmed' && (
                  <div className="row">
                    <button className="btn primary" onClick={() => act(() => api.post('/api/faces/confirm', { face_ids: [face.id] }), `Confirmed ${face.person_name}`)}>Yes, it's {face.person_name}</button>
                    <button className="btn" onClick={() => act(() => api.post('/api/faces/reject', { face_ids: [face.id] }))}>No</button>
                  </div>
                )}
                {face.person_id && face.status === 'confirmed' && (
                  <button className="btn" onClick={() => act(() => api.post('/api/faces/reject', { face_ids: [face.id] }), 'Removed')}>Not {face.person_name} — remove</button>
                )}
                <div className="label">{face.person_id ? 'Change to someone else' : 'Who is this?'}</div>
                <PersonPicker autoFocus={!face.person_id} exclude={face.person_id ? [face.person_id] : []}
                  onPick={(p) => {
                    // after naming an unknown face, move straight on to the next unknown one
                    const next = !face.person_id && faces.find((f) => f.id !== face.id && f.status === 'unknown')
                    act(() => api.post('/api/faces/assign', { face_ids: [face.id], ...p }), `Tagged ${p.name}`).then(() => { if (next) setSel(next.id) })
                  }} />
                {face.status !== 'ignored'
                  ? <button className="btn ghost small" onClick={() => act(() => api.post('/api/faces/ignore', { face_ids: [face.id] }), 'Face ignored')}>Not a family member / not a face</button>
                  : <button className="btn ghost small" onClick={() => act(() => api.post('/api/faces/restore', { face_ids: [face.id] }))}>Stop ignoring this face</button>}
              </div>
            )}
            <div className="muted small viewer-count">{index + 1} of {ids.length} · use ← → keys</div>
          </>}
        </aside>
      </div>
    </div>
  )
}
