import { useEffect, useRef, useState } from 'react'
import { useApp } from '../App.jsx'
import { faceImg, thumb } from '../api.js'

/** Type a name: pick an existing family member or create a new one. */
export function PersonPicker({ onPick, placeholder = 'Who is this?', autoFocus, exclude = [], compact }) {
  const { people } = useApp()
  const [text, setText] = useState('')
  const [open, setOpen] = useState(false)
  const [hi, setHi] = useState(0)
  const ref = useRef(null)
  const t = text.trim().toLowerCase()
  const list = people.filter((p) => !exclude.includes(p.id) && (!t || p.name.toLowerCase().includes(t))).slice(0, 8)
  const exact = people.find((p) => p.name.toLowerCase() === t)
  const options = [...list.map((p) => ({ person: p })), ...(t && !exact ? [{ create: text.trim() }] : [])]

  useEffect(() => {
    const close = (e) => { if (ref.current && !ref.current.contains(e.target)) setOpen(false) }
    document.addEventListener('mousedown', close)
    return () => document.removeEventListener('mousedown', close)
  }, [])

  const choose = (o) => {
    if (!o) return
    onPick(o.person ? { person_id: o.person.id, name: o.person.name } : { new_name: o.create, name: o.create })
    setText(''); setOpen(false)
  }
  return (
    <div className={`picker ${compact ? 'compact' : ''}`} ref={ref}>
      <input value={text} placeholder={placeholder} autoFocus={autoFocus}
        onFocus={() => setOpen(true)}
        onChange={(e) => { setText(e.target.value); setOpen(true); setHi(0) }}
        onKeyDown={(e) => {
          if (e.key === 'ArrowDown') { setHi((h) => Math.min(h + 1, options.length - 1)); e.preventDefault() }
          if (e.key === 'ArrowUp') { setHi((h) => Math.max(h - 1, 0)); e.preventDefault() }
          if (e.key === 'Enter') { choose(exact ? { person: exact } : options[hi]); e.preventDefault() }
          if (e.key === 'Escape') setOpen(false)
        }} />
      {open && options.length > 0 && (
        <div className="picker-menu">
          {options.map((o, i) => (
            <button key={o.person ? o.person.id : 'new'} className={i === hi ? 'hi' : ''}
              onMouseEnter={() => setHi(i)} onMouseDown={(e) => { e.preventDefault(); choose(o) }}>
              {o.person ? (<>
                {o.person.cover ? <img src={faceImg(o.person.cover)} alt="" /> : <span className="avatar-blank" />}
                {o.person.name}
              </>) : <><span className="plus">+</span> Add “{o.create}” as a new family member</>}
            </button>
          ))}
        </div>
      )}
    </div>
  )
}

export function Confidence({ value, status }) {
  if (status === 'confirmed') return <span className="conf ok" title="Verified by you">✓</span>
  if (value == null) return null
  const cls = value >= 70 ? 'hi' : value >= 45 ? 'mid' : 'lo'
  return <span className={`conf ${cls}`} title="Match confidence">{value}%</span>
}

export function FaceTile({ face, selected, onToggle, onOpen, children, size = 'md' }) {
  return (
    <div className={`face-tile ${size} ${selected ? 'sel' : ''}`}>
      <img src={faceImg(face.id)} alt="" loading="lazy" onClick={onToggle || onOpen} />
      {onToggle && <span className="check" onClick={onToggle}>{selected ? '✓' : ''}</span>}
      {face.confidence != null || face.status === 'confirmed' ? <Confidence value={face.confidence} status={face.status} /> : null}
      {onOpen && onToggle && <button className="open" title="Open photo" onClick={onOpen}>⤢</button>}
      {children}
    </div>
  )
}

export function PhotoGrid({ items, onOpen, total, onMore, selection }) {
  return (
    <>
      <div className={`photo-grid ${selection ? 'selecting' : ''}`}>
        {items.map((p, i) => (
          <figure key={p.id} className={`photo ${selection?.has(p.id) ? 'picked' : ''}`}
            onClick={() => (selection ? selection.toggle(p.id) : onOpen(i))}>
            {selection && <span className="pick">{selection.has(p.id) ? '✓' : ''}</span>}
            <Thumb src={thumb(p.id, p.v)} alt={p.name} />
            {(p.mime || '').startsWith('video/') && <span className="play-badge" title="Video">▶</span>}
            {p.people?.length > 0 && (
              <figcaption>{p.people.map((x) => x.name).join(', ')}</figcaption>
            )}
          </figure>
        ))}
      </div>
      {total > items.length && <div className="more"><button className="btn" onClick={onMore}>Show more ({total - items.length} left)</button></div>}
    </>
  )
}

/** After a server restart thumbnails are rebuilt from Google Drive on first view, which can time out while many load
 *  at once: try again a few times instead of leaving a broken image. */
function Thumb({ src, alt }) {
  const [tries, setTries] = useState(0)
  const [failed, setFailed] = useState(false)
  useEffect(() => { setTries(0); setFailed(false) }, [src])
  const url = tries ? `${src}${src.includes('?') ? '&' : '?'}retry=${tries}` : src
  if (failed) return <div className="thumb-missing" title={alt}>Preview not available</div>
  return <img src={url} alt={alt} loading="lazy"
    onError={() => (tries < 3 ? setTimeout(() => setTries((t) => t + 1), 1500 * (tries + 1)) : setFailed(true))} />
}

export function Empty({ title, children }) {
  return <div className="empty"><h3>{title}</h3><div>{children}</div></div>
}

export function useSelection() {
  const [sel, setSel] = useState(() => new Set())
  return {
    sel,
    has: (id) => sel.has(id),
    toggle: (id) => setSel((s) => { const n = new Set(s); n.has(id) ? n.delete(id) : n.add(id); return n }),
    set: (ids) => setSel(new Set(ids)),
    clear: () => setSel(new Set()),
    size: sel.size,
    ids: () => [...sel],
  }
}
