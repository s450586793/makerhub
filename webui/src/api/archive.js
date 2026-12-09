import { apiRequest } from './client.js'

export function submitArchive(url) {
  return apiRequest('/api/archive', {
    method: 'POST',
    body: { url },
  })
}

export function listMissing3mf({ site, state, limit, offset } = {}) {
  const params = new URLSearchParams()
  const entries = { site, state, limit, offset }
  for (const [key, value] of Object.entries(entries)) {
    if (value !== undefined && value !== null && value !== '') {
      params.set(key, String(value))
    }
  }
  const qs = params.toString()
  return apiRequest(qs ? `/api/archive/missing-3mf?${qs}` : '/api/archive/missing-3mf')
}

export function retryMissing3mf(fileId) {
  return apiRequest(`/api/archive/missing-3mf/${fileId}/retry`, {
    method: 'POST',
  })
}

export function retryAllMissing3mf(site = null) {
  return apiRequest('/api/archive/missing-3mf/retry-all', {
    method: 'POST',
    body: { site },
  })
}

export function cancelMissing3mf(fileId) {
  return apiRequest(`/api/archive/missing-3mf/${fileId}/cancel`, {
    method: 'POST',
  })
}

export function getThreeMfQuota() {
  return apiRequest('/api/archive/three-mf-quota')
}
