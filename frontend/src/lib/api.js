const TOKEN_STORAGE_KEY = 'vitascan_access_token'

let unauthorizedHandler = null

export const authStorage = {
  getToken: () => localStorage.getItem(TOKEN_STORAGE_KEY),
  setToken: (token) => {
    if (token) {
      localStorage.setItem(TOKEN_STORAGE_KEY, token)
    } else {
      localStorage.removeItem(TOKEN_STORAGE_KEY)
    }
  },
  onUnauthorized: (cb) => {
    unauthorizedHandler = cb
  },
}

async function request(path, init, options = { auth: true }) {
  const headers = new Headers(init?.headers ?? {})
  if (options.auth !== false) {
    const token = authStorage.getToken()
    if (token) {
      headers.set('Authorization', `Bearer ${token}`)
    }
  }

  const res = await fetch(path, { ...init, headers })
  if (!res.ok) {
    if (res.status === 401 && options.auth !== false) {
      authStorage.setToken(null)
      if (unauthorizedHandler) unauthorizedHandler()
    }
    let message = `Request failed (${res.status})`
    try {
      const errBody = await res.json()
      if (typeof errBody?.detail === 'string') {
        message = errBody.detail
      } else if (Array.isArray(errBody?.detail) && errBody.detail[0]?.msg) {
        message = errBody.detail[0].msg
      }
    } catch {
      // ignore non-JSON body
    }
    throw new Error(message)
  }
  if (res.status === 204) {
    return undefined
  }
  return res.json()
}

export const api = {
  health: () => request('/health', undefined, { auth: false }),

  register: (payload) =>
    request(
      '/api/v1/auth/register',
      {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(payload),
      },
      { auth: false },
    ),
  login: (payload) =>
    request(
      '/api/v1/auth/login',
      {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(payload),
      },
      { auth: false },
    ),
  me: () => request('/api/v1/auth/me'),

  listPatients: () => request('/api/v1/patients?limit=100'),
  createPatient: (payload) =>
    request('/api/v1/patients', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(payload),
    }),
  deletePatient: (patientId) =>
    request(`/api/v1/patients/${patientId}`, { method: 'DELETE' }),

  analyzeScreening: (formData) =>
    request('/api/v1/screenings/analyze', {
      method: 'POST',
      body: formData,
    }),
  listSamples: (patientId) =>
    request(patientId ? `/api/v1/screenings/samples?patient_id=${patientId}` : '/api/v1/screenings/samples'),
  deleteSample: (sampleId) =>
    request(`/api/v1/screenings/samples/${sampleId}`, { method: 'DELETE' }),

  listBloodTests: (patientId) =>
    request(patientId ? `/api/v1/blood-tests?patient_id=${patientId}` : '/api/v1/blood-tests'),
  createBloodTest: (payload) =>
    request('/api/v1/blood-tests', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(payload),
    }),
  deleteBloodTest: (testId) =>
    request(`/api/v1/blood-tests/${testId}`, { method: 'DELETE' }),

  comparePrediction: (payload) =>
    request('/api/v1/analytics/compare', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(payload),
    }),
  listComparisons: () => request('/api/v1/analytics/comparisons'),
  getEvaluation: () => request('/api/v1/analytics/evaluation'),
}
