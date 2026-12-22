async function request(path, options = {}) {
  const res = await fetch(`/api${path}`, {
    headers: { 'Content-Type': 'application/json' },
    ...options,
    body: options.body ? JSON.stringify(options.body) : undefined,
  })
  if (res.status === 204) return null
  const data = await res.json().catch(() => null)
  if (!res.ok) {
    const detail = data?.detail
    const message = Array.isArray(detail) ? detail.map((d) => d.msg).join(', ') : detail
    throw new Error(message || `HTTP ${res.status}`)
  }
  return data
}

export const api = {
  listDomains: () => request('/domains'),
  getDomain: (host) => request(`/domains/${encodeURIComponent(host)}`),
  createDomain: (host) => request('/domains', { method: 'POST', body: { host } }),
  deleteDomain: (host) => request(`/domains/${encodeURIComponent(host)}`, { method: 'DELETE' }),
  listLinks: (host, { status, type, limit, offset }) => {
    const params = new URLSearchParams({ limit, offset })
    if (status) params.set('status', status)
    if (type) params.set('type', type)
    return request(`/domains/${encodeURIComponent(host)}/links?${params}`)
  },
  addLinks: (urls, download) => request('/links', { method: 'POST', body: { urls, download } }),
  listArticles: ({ domain, q, person, limit, offset }) => {
    const params = new URLSearchParams({ limit, offset })
    if (domain) params.set('domain', domain)
    if (person) params.set('person', person)
    if (q) params.set('q', q)
    return request(`/articles?${params}`)
  },
  searchArticles: ({ domain, q, limit, offset }) => {
    const params = new URLSearchParams({ q, limit, offset })
    if (domain) params.set('domain', domain)
    return request(`/articles/search?${params}`)
  },
  similarArticles: (id) => request(`/articles/${id}/similar`),
  findSimilarArticles: (id) => request(`/articles/${id}/similar`, { method: 'POST' }),
  listImages: ({ domain, q, face, limit, offset }) => {
    const params = new URLSearchParams({ limit, offset })
    if (domain) params.set('domain', domain)
    if (q) params.set('q', q)
    if (face) params.set('face', face)
    return request(`/images?${params}`)
  },
  listPersons: ({ q, limit, offset }) => {
    const params = new URLSearchParams({ limit, offset })
    if (q) params.set('q', q)
    return request(`/persons?${params}`)
  },
  getPerson: (id) => request(`/persons/${id}`),
  updatePerson: (id, body) => request(`/persons/${id}`, { method: 'PATCH', body }),
  linkPersonWikipedia: (id) => request(`/persons/${id}/wiki`, { method: 'POST' }),
  personImageUrl: (imageId) => `/api/person-images/${imageId}`,
  getArticle: (id) => request(`/articles/${id}`),
  parseLink: (linkId) => request(`/links/${linkId}/parse`, { method: 'POST' }),
  detectFaces: (articleId) => request(`/articles/${articleId}/faces`, { method: 'POST' }),
  faceUrl: (faceId) => `/api/faces/${faceId}.jpg`,
  analyzeArticle: (articleId) => request(`/articles/${articleId}/nlp`, { method: 'POST' }),
  articleTextUrl: (articleId) => `/api/articles/${articleId}/text`,
  parseDomainArticles: (host, reparse = false) =>
    request(`/domains/${encodeURIComponent(host)}/articles/parse?reparse=${reparse}`, { method: 'POST' }),
  listFeeds: (host) => request(host ? `/domains/${encodeURIComponent(host)}/feeds` : '/feeds'),
  createFeed: (host, url) =>
    request(`/domains/${encodeURIComponent(host)}/feeds`, { method: 'POST', body: { url } }),
  deleteFeed: (id) => request(`/feeds/${id}`, { method: 'DELETE' }),
  fetchFeed: (id, download) => request(`/feeds/${id}/fetch?download=${download}`, { method: 'POST' }),
  fetchFeeds: (host, download) =>
    request(`${host ? `/domains/${encodeURIComponent(host)}` : ''}/feeds/fetch?download=${download}`, {
      method: 'POST',
    }),
}

export function formatDate(value) {
  return value ? new Date(value).toLocaleString('hu-HU') : '–'
}

// Olvasható URL (a %-kódolt ékezetek visszaalakítva), séma nélkül
export function displayUrl(url) {
  const short = url.replace(/^https?:\/\//, '')
  try {
    return decodeURI(short)
  } catch {
    return short
  }
}
