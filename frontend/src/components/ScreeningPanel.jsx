import { useState } from 'react'
import { api } from '../lib/api.js'
import { ArrowRight } from './icons.jsx'

const REGIONS = [
  { id: 'eyes', title: 'Eyes (Conjunctiva)', meta: 'Iron / Anemia · Pallor cue' },
  { id: 'tongue', title: 'Tongue', meta: 'Vitamin B12 / Folate · Glossitis' },
  { id: 'nails', title: 'Nails', meta: 'Biotin / Zinc · Pallor & ridging' },
  { id: 'skin', title: 'Skin', meta: 'Vitamin D / C · Tone & pallor' },
]

export default function ScreeningPanel({ userRole, patients, samples, onRefresh }) {
  const [patientId, setPatientId] = useState('')
  const [region, setRegion] = useState('eyes')
  const [backbone, setBackbone] = useState('mobilenet_v2')
  const [enforceQuality, setEnforceQuality] = useState(false)
  const [file, setFile] = useState(null)
  const [previewUrl, setPreviewUrl] = useState(null)
  const [loading, setLoading] = useState(false)
  const [error, setError] = useState(null)
  const [result, setResult] = useState(null)

  const [showQuickPatient, setShowQuickPatient] = useState(false)
  const [quickCode, setQuickCode] = useState('')
  const [quickName, setQuickName] = useState('')
  const [quickAge, setQuickAge] = useState('28')
  const [quickSex, setQuickSex] = useState('female')

  const resolvedPatientId = patientId || (patients[0]?.id ? String(patients[0].id) : '')

  function handleFileChange(selected) {
    if (previewUrl) URL.revokeObjectURL(previewUrl)
    setFile(selected)
    setPreviewUrl(selected ? URL.createObjectURL(selected) : null)
    setError(null)
  }

  async function handleQuickPatient(e) {
    e.preventDefault()
    setError(null)
    try {
      const created = await api.createPatient({
        external_code: quickCode.trim(),
        full_name: quickName.trim(),
        age: Number(quickAge),
        sex: quickSex,
      })
      await onRefresh()
      setPatientId(String(created.id))
      setShowQuickPatient(false)
      setQuickCode('')
      setQuickName('')
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Failed to register patient')
    }
  }

  async function handleAnalyze(e) {
    e.preventDefault()
    if (!resolvedPatientId) {
      setError('Please select or register a patient first.')
      return
    }
    if (!file) {
      setError('Please choose an image file to screen.')
      return
    }

    setLoading(true)
    setError(null)
    try {
      const formData = new FormData()
      formData.append('patient_id', resolvedPatientId)
      formData.append('body_region', region)
      formData.append('model_backbone', backbone)
      formData.append('enforce_quality', String(enforceQuality))
      formData.append('file', file)
      const res = await api.analyzeScreening(formData)
      setResult(res)
      await onRefresh()
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Screening failed')
    } finally {
      setLoading(false)
    }
  }

  return (
    <div className="form-grid">
      <div className="ws__grid ws__grid--2">
        {/* Upload & Inference Form */}
        <div className="card">
          <div className="card__head">
            <div>
              <h3 className="card__title">AI Image Screening</h3>
              <p className="card__sub">Upload nails, tongue, eyes, or skin photos for CNN screening.</p>
            </div>
            {userRole === 'clinician' && (
              <button
                type="button"
                className="btn-ghost"
                onClick={() => setShowQuickPatient((v) => !v)}
              >
                {showQuickPatient ? 'Close' : '+ Quick Patient'}
              </button>
            )}
          </div>

          {userRole === 'clinician' && showQuickPatient && (
            <form onSubmit={handleQuickPatient} className="form-grid card card--highlight" style={{ marginBottom: 16 }}>
              <div className="form-row">
                <div className="field">
                  <label htmlFor="qp-code">Study Code</label>
                  <input
                    id="qp-code"
                    className="input"
                    placeholder="PAT-101"
                    value={quickCode}
                    onChange={(e) => setQuickCode(e.target.value)}
                    required
                  />
                </div>
                <div className="field">
                  <label htmlFor="qp-name">Full Name</label>
                  <input
                    id="qp-name"
                    className="input"
                    placeholder="Asha Rao"
                    value={quickName}
                    onChange={(e) => setQuickName(e.target.value)}
                    required
                  />
                </div>
                <div className="field">
                  <label htmlFor="qp-age">Age</label>
                  <input
                    id="qp-age"
                    type="number"
                    className="input"
                    value={quickAge}
                    onChange={(e) => setQuickAge(e.target.value)}
                    required
                  />
                </div>
                <div className="field">
                  <label htmlFor="qp-sex">Sex</label>
                  <select
                    id="qp-sex"
                    className="select"
                    value={quickSex}
                    onChange={(e) => setQuickSex(e.target.value)}
                  >
                    <option value="female">Female</option>
                    <option value="male">Male</option>
                    <option value="other">Other</option>
                  </select>
                </div>
              </div>
              <button type="submit" className="btn-glow">Register Patient</button>
            </form>
          )}

          {error && <div className="ws__alert">{error}</div>}

          <form onSubmit={handleAnalyze} className="form-grid">
            <div className="form-row">
              <div className="field">
                <label htmlFor="scr-patient">Patient</label>
                <select
                  id="scr-patient"
                  className="select"
                  value={resolvedPatientId}
                  onChange={(e) => setPatientId(e.target.value)}
                >
                  {patients.length === 0 ? (
                    <option value="">No patients registered</option>
                  ) : (
                    patients.map((p) => (
                      <option key={p.id} value={p.id}>
                        {p.external_code} — {p.full_name} ({p.age}y, {p.sex})
                      </option>
                    ))
                  )}
                </select>
              </div>
              <div className="field">
                <label htmlFor="scr-backbone">CNN Backbone</label>
                <select
                  id="scr-backbone"
                  className="select"
                  value={backbone}
                  onChange={(e) => setBackbone(e.target.value)}
                >
                  <option value="mobilenet_v2">MobileNetV2 (Edge / Fast)</option>
                  <option value="resnet50">ResNet50 (Deep Baseline)</option>
                </select>
              </div>
            </div>

            <div className="field">
              <label>Anatomical Region</label>
              <div className="region-grid">
                {REGIONS.map((r) => (
                  <button
                    key={r.id}
                    type="button"
                    className={`region-btn ${region === r.id ? 'is-active' : ''}`}
                    onClick={() => setRegion(r.id)}
                  >
                    <strong>{r.title}</strong>
                    <span>{r.meta}</span>
                  </button>
                ))}
              </div>
            </div>

            <label className="dropzone">
              {previewUrl ? (
                <>
                  <img src={previewUrl} alt="Screening preview" />
                  <span style={{ fontSize: 12, color: 'var(--ink-faint)' }}>
                    {file?.name} — click to replace
                  </span>
                </>
              ) : (
                <>
                  <strong style={{ fontSize: 14 }}>Upload clinical or smartphone image</strong>
                  <span style={{ fontSize: 12, color: 'var(--ink-faint)' }}>
                    PNG, JPG, or WEBP under diffused natural light
                  </span>
                </>
              )}
              <input
                type="file"
                accept="image/*"
                onChange={(e) => handleFileChange(e.target.files?.[0] ?? null)}
              />
            </label>

            <div style={{ display: 'flex', flexWrap: 'wrap', justifyContent: 'space-between', alignItems: 'center', gap: 14 }}>
              <label style={{ display: 'inline-flex', alignItems: 'center', gap: 8, fontSize: 12, color: 'var(--ink-faint)' }}>
                <input
                  type="checkbox"
                  checked={enforceQuality}
                  onChange={(e) => setEnforceQuality(e.target.checked)}
                />
                Enforce strict blur &amp; brightness gate
              </label>

              <button type="submit" className="btn-glow" disabled={loading}>
                <span>{loading ? 'Analyzing...' : 'Run AI screening'}</span>
                <ArrowRight />
              </button>
            </div>
          </form>
        </div>

        {/* Prediction Result */}
        <div className="card card--highlight">
          {result ? (
            <>
              <div className="card__head">
                <div>
                  <div className="ws__eyebrow">Prediction #{result.prediction.id}</div>
                  <h3 className="card__title" style={{ textTransform: 'capitalize' }}>
                    {result.prediction.target_vitamin.replace('_', ' / ')}
                  </h3>
                </div>
                <span
                  className={`chip ${
                    result.prediction.predicted_label === 'likely_deficient' ? 'chip--danger' : 'chip--ok'
                  }`}
                >
                  {result.prediction.predicted_label.replace('_', ' ')}
                </span>
              </div>

              <div>
                <div style={{ display: 'flex', justifyContent: 'space-between', fontSize: 13 }}>
                  <span style={{ color: 'var(--ink-soft)' }}>Deficiency Risk Probability</span>
                  <strong>{(result.prediction.deficiency_probability * 100).toFixed(1)}%</strong>
                </div>
                <div className="meter">
                  <div
                    className={`meter__fill ${
                      result.prediction.predicted_label === 'normal' ? 'meter__fill--ok' : ''
                    }`}
                    style={{ width: `${Math.round(result.prediction.deficiency_probability * 100)}%` }}
                  />
                </div>
                <div style={{ display: 'flex', justifyContent: 'space-between', fontSize: 11.5, color: 'var(--ink-faint)' }}>
                  <span>Confidence: {(result.prediction.confidence_score * 100).toFixed(1)}%</span>
                  <span>{result.prediction.model_name} · {result.prediction.model_mode}</span>
                </div>
              </div>

              <div className="mini-stats">
                <div className="mini-stat">
                  <span>Quality Gate</span>
                  <strong>{result.sample.quality_passed ? 'Passed' : 'Low Quality'}</strong>
                </div>
                <div className="mini-stat">
                  <span>Pallor Index</span>
                  <strong>{result.sample.pallor_index.toFixed(3)}</strong>
                </div>
                <div className="mini-stat">
                  <span>Erythema Index</span>
                  <strong>{result.sample.erythema_index.toFixed(3)}</strong>
                </div>
                <div className="mini-stat">
                  <span>Blur Score</span>
                  <strong>{result.sample.blur_score}</strong>
                </div>
                <div className="mini-stat">
                  <span>Brightness</span>
                  <strong>{result.sample.brightness_score}</strong>
                </div>
                <div className="mini-stat">
                  <span>Resolution</span>
                  <strong>{result.sample.width}×{result.sample.height}</strong>
                </div>
              </div>

              <p className="disclaimer">{result.disclaimer}</p>
            </>
          ) : (
            <div style={{ padding: '44px 12px', textAlign: 'center' }}>
              <h3 className="card__title">Awaiting Image Sample</h3>
              <p className="card__sub" style={{ maxWidth: 320, margin: '8px auto 0' }}>
                Select a patient and anatomical region, then upload an image to compute deficiency
                risk and colorimetry indices.
              </p>
            </div>
          )}
        </div>
      </div>

      {/* Recent Screenings Table */}
      <div className="card">
        <div className="card__head">
          <h3 className="card__title">Recent Screenings ({samples.length})</h3>
        </div>
        {samples.length === 0 ? (
          <p className="card__sub">No screening samples recorded yet.</p>
        ) : (
          <div className="table-wrap">
            <table className="ws-table">
              <thead>
                <tr>
                  <th>Sample</th>
                  <th>Patient</th>
                  <th>Region</th>
                  <th>Prediction</th>
                  <th>Probability</th>
                  <th>Pallor / Erythema</th>
                  <th style={{ textAlign: 'right' }}>Action</th>
                </tr>
              </thead>
              <tbody>
                {samples.map((s) => {
                  const pat = patients.find((p) => p.id === s.patient_id)
                  const pred = s.latest_prediction
                  return (
                    <tr key={s.id}>
                      <td>#{s.id} · {s.original_filename}</td>
                      <td>{pat?.external_code ?? `#${s.patient_id}`}</td>
                      <td style={{ textTransform: 'capitalize' }}>{s.body_region}</td>
                      <td>
                        {pred ? (
                          <span className={`chip ${pred.predicted_label === 'likely_deficient' ? 'chip--danger' : 'chip--ok'}`}>
                            {pred.predicted_label.replace('_', ' ')}
                          </span>
                        ) : '—'}
                      </td>
                      <td>{pred ? `${(pred.deficiency_probability * 100).toFixed(1)}%` : '—'}</td>
                      <td style={{ color: 'var(--ink-faint)' }}>
                        {s.pallor_index.toFixed(3)} / {s.erythema_index.toFixed(3)}
                      </td>
                      <td style={{ textAlign: 'right' }}>
                        <button
                          type="button"
                          className="btn-ghost btn-ghost--danger"
                          onClick={async () => {
                            await api.deleteSample(s.id)
                            if (result?.sample.id === s.id) setResult(null)
                            await onRefresh()
                          }}
                        >
                          Delete
                        </button>
                      </td>
                    </tr>
                  )
                })}
              </tbody>
            </table>
          </div>
        )}
      </div>
    </div>
  )
}
