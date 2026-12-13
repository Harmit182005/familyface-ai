import { Link } from 'react-router-dom'
import { useApp } from '../App.jsx'
import { faceImg, plural } from '../api.js'

export default function Dashboard() {
  const { stats, people, isAdmin } = useApp()
  const s = stats || {}
  const photos = (s.analysed || 0) - (s.videos || 0)
  const family = (s.faces || 0) - (s.ignored || 0) // faces of people, not strangers in the background
  const top = [...people].sort((a, b) => b.photo_count - a.photo_count).slice(0, 12)
  return (
    <div className="page">
      <header className="page-head">
        <div>
          <h1>Your family photo library</h1>
          <p className="muted">Browse every photo and video, or open a family member to see all of their memories.</p>
        </div>
      </header>

      <section className="stats">
        <Stat n={s.analysed} label="photos & videos" to="/photos" sub={`${plural(photos, 'photo')} · ${plural(s.videos || 0, 'video')}`} />
        <Stat n={s.people} label="family members" to="/people" />
        <Stat n={s.identified} label="faces identified" sub={family ? `${Math.round((100 * s.identified) / family)}% of ${family} family faces${isAdmin && s.ignored ? ` · ${s.ignored} background faces ignored` : ''}` : null} />
        {isAdmin && <Stat n={(s.suggested || 0) + (s.clusters || 0)} label="items to review" sub={s.clusters ? `${s.clusters} unnamed groups · ${s.suggested} matches to check` : null} to="/review" hot />}
      </section>

      {isAdmin && s.faces > 0 && (s.clusters > 0 || s.suggested > 0) && (
        <div className="callout">
          <div><b>Next step:</b> Check the uncertain matches and name the remaining groups.</div>
          <Link className="btn primary" to="/review">Review faces</Link>
        </div>
      )}

      {top.length > 0 && (
        <section className="card">
          <div className="card-head"><h2>Family members</h2><Link to="/people">See all</Link></div>
          <div className="people-strip">
            {top.map((p) => (
              <Link key={p.id} to={`/people/${p.id}`} className="person-chip">
                {p.cover ? <img src={faceImg(p.cover)} alt="" /> : <span className="avatar-blank" />}
                <b>{p.name}</b><span className="muted small">{plural(p.photo_count, 'photo')}</span>
              </Link>
            ))}
          </div>
        </section>
      )}
    </div>
  )
}

function Stat({ n, label, sub, to, hot }) {
  const body = (<>
    <div className={`stat-n ${hot && n ? 'hot' : ''}`}>{n ?? '–'}</div>
    <div className="stat-l">{label}</div>
    {sub && <div className="stat-s">{sub}</div>}
  </>)
  return to ? <Link to={to} className="stat">{body}</Link> : <div className="stat">{body}</div>
}
