async function req(method, url, body) {
  const res = await fetch(url, {
    method,
    headers: body ? { 'Content-Type': 'application/json' } : undefined,
    body: body ? JSON.stringify(body) : undefined,
    credentials: 'same-origin',
  })
  if (!res.ok) {
    let msg = res.statusText
    try { msg = (await res.json()).detail || msg } catch { /* not json */ }
    throw new Error(msg)
  }
  return res.json()
}

export const api = {
  get: (u) => req('GET', u),
  post: (u, b = {}) => req('POST', u, b),
  patch: (u, b) => req('PATCH', u, b),
  del: (u) => req('DELETE', u),
}

// v = when the photo was last analysed: a new value gives a new URL, so a replaced photo is never served from cache
const ver = (v) => (v ? `?v=${encodeURIComponent(v)}` : '')
export const thumb = (id, v) => `/api/photos/${id}/thumb${ver(v)}`
export const preview = (id, v) => `/api/photos/${id}/preview${ver(v)}`
export const original = (id, v) => `/api/photos/${id}/original${ver(v)}`
// "1 photo", "2 photos"
export const plural = (n, word, many = word + 's') => `${n ?? 0} ${n === 1 ? word : many}`

export const faceImg = (id) => `/api/faces/${id}/crop`
// downloads of the original, full-quality files (open to everyone)
export const downloadUrl = (id) => `/api/photos/${id}/original?download=1`
export const zipUrl = (params) => `/api/download/zip?${new URLSearchParams(params)}`
export function startDownload(url) {
  const a = document.createElement('a')
  a.href = url; a.download = ''; document.body.appendChild(a); a.click(); a.remove()
}
