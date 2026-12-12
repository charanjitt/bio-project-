import { useState } from 'react'
import { api } from '../lib/api.js'
import { ArrowRight } from './icons.jsx'

export default function LabsPanel({ userRole, patients, bloodTests, onRefresh }) {
  const [externalCode, setExternalCode] = useState('')
  const [fullName, setFullName] = useState('')
  const [age, setAge] = useState('30')
  const [sex, setSex] = useState('female')
  const [fitzpatrick, setFitzpatrick] = useState('4')

  const [labPatientId, setLabPatientId] = useState('')
  const [testDate, setTestDate] = useState(() => new Date().toISOString().slice(0, 10))
  const [hemoglobin, setHemoglobin] = useState('11.2')
  const [ferritin, setFerritin] = useState('18')
  const [b12, setB12] = useState('290')
  const [folate, setFolate] = useState('')
  const [vitD, setVitD] = useState('')
  const [zinc, setZinc] = useState('')
  const [biotin, setBiotin] = useState('')
  const [notes, setNotes] = useState('')

  const [savingPatient, setSavingPatient] = useState(false)
  const [savingLab, setSavingLab] = useState(false)
  const [error, setError] = useState(null)

  const resolvedLabPatientId = labPatientId || (patients[0]?.id ? String(patients[0].id) : '')

  async function handleCreatePatient(e) {
    e.preventDefault()
    setSavingPatient(true)
    setError(null)
    try {
      const created = await api.createPatient({
        external_code: externalCode.trim(),
        full_name: fullName.trim(),
        age: Number(age),
        sex,
        skin_tone_fitzpatrick: fitzpatrick ? Number(fitzpatrick) : null,
      })
      setExternalCode('')
      setFullName('')
      setLabPatientId(String(created.id))
      await onRefresh()
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Failed to create patient')
    } finally {
      setSavingPatient(false)
    }
  }

  function optionalFloat(val) {
    const trimmed = val.trim()
    return trimmed === '' ? null : Number(trimmed)
  }

  async function handleCreateLab(e) {
    e.preventDefault()
    if (!resolvedLabPatientId) {
      setError('Select or register a patient before recording blood test results.')
      return
    }
    setSavingLab(true)
    setError(null)
    try {
      await api.createBloodTest({
        patient_id: Number(resolvedLabPatientId),
        test_date: testDate,
        hemoglobin_g_dl: optionalFloat(hemoglobin),
        ferritin_ng_ml: optionalFloat(ferritin),
        vitamin_b12_pg_ml: optionalFloat(b12),
        folate_ng_ml: optionalFloat(folate),
        vitamin_d_ng_ml: optionalFloat(vitD),
        zinc_ug_dl: optionalFloat(zinc),
        biotin_pg_ml: optionalFloat(biotin),
        notes: notes.trim() || null,
      })
      setNotes('')
      await onRefresh()
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Failed to record blood panel')
    } finally {
      setSavingLab(false)
    }
  }

  return (
    <div className="form-grid">
      {error && <div className="ws__alert">{error}</div>}

      <div className="ws__grid ws__grid--even">
        {/* Patients Directory */}
        <div className="card">
          <div className="card__head">
            <div>
              <h3 className="card__title">
                {userRole === 'clinician' ? 'Patients' : 'My Patient Profile'}
              </h3>
              <p className="card__sub">Demographics and Fitzpatrick tone metadata.</p>
            </div>
          </div>

          {userRole === 'clinician' && (
            <form onSubmit={handleCreatePatient} className="form-grid" style={{ marginBottom: 20 }}>
              <div className="form-row">
                <div className="field">
                  <label htmlFor="pat-code">External Code</label>
                  <input
                    id="pat-code"
                    className="input"
                    placeholder="PAT-001"
                    value={externalCode}
                    onChange={(e) => setExternalCode(e.target.value)}
                    required
                  />
                </div>
                <div className="field">
                  <label htmlFor="pat-name">Full Name</label>
                  <input
                    id="pat-name"
                    className="input"
                    placeholder="Priya Nair"
                    value={fullName}
                    onChange={(e) => setFullName(e.target.value)}
                    required
                  />
                </div>
              </div>

              <div className="form-row">
                <div className="field">
                  <label htmlFor="pat-age">Age</label>
                  <input
                    id="pat-age"
                    type="number"
                    className="input"
                    min="0"
                    max="125"
                    value={age}
                    onChange={(e) => setAge(e.target.value)}
                    required
                  />
                </div>
                <div className="field">
                  <label htmlFor="pat-sex">Sex</label>
                  <select id="pat-sex" className="select" value={sex} onChange={(e) => setSex(e.target.value)}>
                    <option value="female">Female</option>
                    <option value="male">Male</option>
                    <option value="other">Other</option>
                  </select>
                </div>
                <div className="field">
                  <label htmlFor="pat-fitz">Fitzpatrick</label>
                  <select
                    id="pat-fitz"
                    className="select"
                    value={fitzpatrick}
                    onChange={(e) => setFitzpatrick(e.target.value)}
                  >
                    <option value="">Unset</option>
                    {[1, 2, 3, 4, 5, 6].map((n) => (
                      <option key={n} value={n}>Type {n}</option>
                    ))}
                  </select>
                </div>
              </div>

              <button type="submit" className="btn-glow" disabled={savingPatient}>
                <span>{savingPatient ? 'Saving...' : 'Register patient'}</span>
                <ArrowRight />
              </button>
            </form>
          )}

          {patients.length === 0 ? (
            <p className="card__sub">No patients registered.</p>
          ) : (
            <div className="table-wrap">
              <table className="ws-table">
                <thead>
                  <tr>
                    <th>Code</th>
                    <th>Name</th>
                    <th>Demographics</th>
                    {userRole === 'clinician' && <th style={{ textAlign: 'right' }}>Action</th>}
                  </tr>
                </thead>
                <tbody>
                  {patients.map((p) => (
                    <tr key={p.id}>
                      <td>{p.external_code}</td>
                      <td>{p.full_name}</td>
                      <td style={{ color: 'var(--ink-faint)' }}>
                        {p.age}y · {p.sex}{p.skin_tone_fitzpatrick ? ` · Fitz ${p.skin_tone_fitzpatrick}` : ''}
                      </td>
                      {userRole === 'clinician' && (
                        <td style={{ textAlign: 'right' }}>
                          <button
                            type="button"
                            className="btn-ghost btn-ghost--danger"
                            onClick={async () => {
                              await api.deletePatient(p.id)
                              await onRefresh()
                            }}
                          >
                            Delete
                          </button>
                        </td>
                      )}
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}
        </div>

        {/* Blood Tests */}
        <div className="card">
          <div className="card__head">
            <div>
              <h3 className="card__title">Laboratory Blood Tests</h3>
              <p className="card__sub">Clinical thresholds flag deficient markers automatically.</p>
            </div>
          </div>

          {userRole === 'clinician' && (
            <form onSubmit={handleCreateLab} className="form-grid" style={{ marginBottom: 20 }}>
              <div className="form-row">
                <div className="field">
                  <label htmlFor="lab-patient">Patient</label>
                  <select
                    id="lab-patient"
                    className="select"
                    value={resolvedLabPatientId}
                    onChange={(e) => setLabPatientId(e.target.value)}
                  >
                    {patients.length === 0 ? (
                      <option value="">Register a patient first</option>
                    ) : (
                      patients.map((p) => (
                        <option key={p.id} value={p.id}>
                          {p.external_code} — {p.full_name}
                        </option>
                      ))
                    )}
                  </select>
                </div>
                <div className="field">
                  <label htmlFor="lab-date">Test Date</label>
                  <input
                    id="lab-date"
                    type="date"
                    className="input"
                    value={testDate}
                    onChange={(e) => setTestDate(e.target.value)}
                    required
                  />
                </div>
              </div>

              <div className="form-row">
                <div className="field">
                  <label htmlFor="lab-hb">Hemoglobin (g/dL)</label>
                  <input id="lab-hb" type="number" step="0.1" className="input" value={hemoglobin} onChange={(e) => setHemoglobin(e.target.value)} />
                </div>
                <div className="field">
                  <label htmlFor="lab-fer">Ferritin (ng/mL)</label>
                  <input id="lab-fer" type="number" step="0.1" className="input" value={ferritin} onChange={(e) => setFerritin(e.target.value)} />
                </div>
                <div className="field">
                  <label htmlFor="lab-b12">Vit B12 (pg/mL)</label>
                  <input id="lab-b12" type="number" step="1" className="input" value={b12} onChange={(e) => setB12(e.target.value)} />
                </div>
              </div>

              <div className="form-row">
                <div className="field">
                  <label htmlFor="lab-fol">Folate (ng/mL)</label>
                  <input id="lab-fol" type="number" step="0.1" className="input" value={folate} onChange={(e) => setFolate(e.target.value)} />
                </div>
                <div className="field">
                  <label htmlFor="lab-vitd">Vit D (ng/mL)</label>
                  <input id="lab-vitd" type="number" step="0.1" className="input" value={vitD} onChange={(e) => setVitD(e.target.value)} />
                </div>
                <div className="field">
                  <label htmlFor="lab-zinc">Zinc (µg/dL)</label>
                  <input id="lab-zinc" type="number" step="0.1" className="input" value={zinc} onChange={(e) => setZinc(e.target.value)} />
                </div>
                <div className="field">
                  <label htmlFor="lab-bio">Biotin (pg/mL)</label>
                  <input id="lab-bio" type="number" step="1" className="input" value={biotin} onChange={(e) => setBiotin(e.target.value)} />
                </div>
              </div>

              <div className="field">
                <label htmlFor="lab-notes">Lab Notes</label>
                <input id="lab-notes" className="input" placeholder="Optional clinical remarks" value={notes} onChange={(e) => setNotes(e.target.value)} />
              </div>

              <button type="submit" className="btn-glow" disabled={savingLab}>
                <span>{savingLab ? 'Recording...' : 'Record blood panel'}</span>
                <ArrowRight />
              </button>
            </form>
          )}

          {bloodTests.length === 0 ? (
            <p className="card__sub">No blood panels recorded yet.</p>
          ) : (
            <div className="table-wrap">
              <table className="ws-table">
                <thead>
                  <tr>
                    <th>Lab</th>
                    <th>Patient</th>
                    <th>Status</th>
                    <th>Markers</th>
                    {userRole === 'clinician' && <th style={{ textAlign: 'right' }}>Action</th>}
                  </tr>
                </thead>
                <tbody>
                  {bloodTests.map((bt) => {
                    const pat = patients.find((p) => p.id === bt.patient_id)
                    return (
                      <tr key={bt.id}>
                        <td>#{bt.id} · {bt.test_date}</td>
                        <td>{pat?.external_code ?? `#${bt.patient_id}`}</td>
                        <td>
                          <span className={`chip ${bt.clinical_status === 'deficient' ? 'chip--danger' : 'chip--ok'}`}>
                            {bt.clinical_status}
                          </span>
                        </td>
                        <td style={{ color: 'var(--ink-faint)' }}>
                          {bt.hemoglobin_g_dl !== null ? `Hb ${bt.hemoglobin_g_dl} ` : ''}
                          {bt.ferritin_ng_ml !== null ? `Fer ${bt.ferritin_ng_ml} ` : ''}
                          {bt.vitamin_b12_pg_ml !== null ? `B12 ${bt.vitamin_b12_pg_ml}` : ''}
                        </td>
                        {userRole === 'clinician' && (
                          <td style={{ textAlign: 'right' }}>
                            <button
                              type="button"
                              className="btn-ghost btn-ghost--danger"
                              onClick={async () => {
                                await api.deleteBloodTest(bt.id)
                                await onRefresh()
                              }}
                            >
                              Delete
                            </button>
                          </td>
                        )}
                      </tr>
                    )
                  })}
                </tbody>
              </table>
            </div>
          )}
        </div>
      </div>
    </div>
  )
}
