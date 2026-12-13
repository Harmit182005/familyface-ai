import { useState } from 'react'
import { Link } from 'react-router-dom'
import { useApp } from '../App.jsx'
import { api, faceImg, plural } from '../api.js'
import { Empty } from '../components/common.jsx'

export default function People() {
  const { people, refresh, notify, isAdmin } = useApp()
  const [name, setName] = useState('')
  const [q, setQ] = useState('')
  const add = async (e) => {
    e.preventDefault()
    try { await api.post('/api/people', { name }); setName(''); refresh(); notify(`Added ${name}`) } catch (err) { notify(err.message, 'err') }
  }
  const list = people.filter((p) => p.name.toLowerCase().includes(q.toLowerCase()))
  return (
    <div className="page">
      <header className="page-head">
        <div><h1>Family members</h1><p className="muted">{plural(people.length, 'person', 'people')} · open someone to see their gallery and correct matches</p></div>
        <div className="toolbar">
          <input className="search" value={q} onChange={(e) => setQ(e.target.value)} placeholder="Find a person…" />
          {isAdmin && <form onSubmit={add} className="inline-form">
            <input value={name} onChange={(e) => setName(e.target.value)} placeholder="New member name" />
            <button className="btn" disabled={!name.trim()}>Add</button>
          </form>}
        </div>
      </header>
      {people.length === 0
        ? <Empty title="No family members yet">{isAdmin ? <>Go to <Link to="/review">Review faces</Link> and name the groups of faces that were found.</> : 'The admin has not named anyone yet.'}</Empty>
        : (
          <div className="people-grid">
            {list.map((p) => (
              <Link key={p.id} to={`/people/${p.id}`} className="person-card">
                {p.cover ? <img src={faceImg(p.cover)} alt="" /> : <div className="avatar-blank big" />}
                <div className="pc-body">
                  <b>{p.name}</b>
                  {p.relation && <span className="muted small">{p.relation}</span>}
                  <span className="muted small">{plural(p.photo_count, 'photo')}</span>
                  {isAdmin && p.suggested_count > 0 && <span className="pill suggested">{p.suggested_count} to check</span>}
                </div>
              </Link>
            ))}
          </div>
        )}
    </div>
  )
}
