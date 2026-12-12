import { useMemo, useState } from 'react'
import { api } from '../lib/api.js'
import { ArrowRight } from './icons.jsx'

function fmtPct(v) {
  return v === null || v === undefined ? '—' : `${(v * 100).toFixed(1)}%`
}

function fmtCorr(v) {
  return v === null || v === undefined ? '—' : v.toFixed(3)
}

export default function ValidationPanel({
  patients,
  samples,
  bloodTests,
  comparisons,
  evaluation,
  onRefresh,
}) {
  const screenedSamples = useMemo(
    () => samples.filter((s) => s.latest_prediction !== null),
    [samples],
  )
  const [selectedSampleId, setSelectedSampleId] = useState('')
  const [selectedTestId, setSelectedTestId] = useState('')
  const [pairing, setPairing] = useState(false)
  const [error, setError] = useState(null)

  const activeSample =
    screenedSamples.find((s) => String(s.id) === selectedSampleId) ?? screenedSamples[0]

  const matchingTests = useMemo(() => {
    if (!activeSample) return bloodTests
    return bloodTests.filter((bt) => bt.patient_id === activeSample.patient_id)
  }, [activeSample, bloodTests])

  const resolvedTestId =
    matchingTests.find((t) => String(t.id) === selectedTestId)?.id ??
    matchingTests[0]?.id

  async function handleCompare(e) {
    e.preventDefault()
    if (!activeSample?.latest_prediction || !resolvedTestId) {
      setError('Select a screened prediction and a matching patient blood test.')
      return
    }
    setPairing(true)
    setError(null)
    try {
      await api.comparePrediction({
        prediction_id: activeSample.latest_prediction.id,
        blood_test_id: resolvedTestId,
      })
      await onRefresh()
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Comparison failed')
    } finally {
      setPairing(false)
    }
  }

  return (
    <div className="form-grid">
      {/* Pair Prediction vs Blood Test */}
      <div className="card card--highlight">
        <div className="card__head">
          <div>
            <h3 className="card__title">Pair Image Prediction with Blood Test</h3>
            <p className="card__sub">Verify whether AI screening matches laboratory ground truth.</p>
          </div>
        </div>

        {error && <div className="ws__alert">{error}</div>}

        <form onSubmit={handleCompare} className="form-row" style={{ alignItems: 'end' }}>
          <div className="field">
            <label htmlFor="val-pred">AI Screening Prediction</label>
            <select
              id="val-pred"
              className="select"
              value={activeSample ? String(activeSample.id) : ''}
              onChange={(e) => setSelectedSampleId(e.target.value)}
            >
              {screenedSamples.length === 0 ? (
                <option value="">No screened images yet</option>
              ) : (
                screenedSamples.map((s) => {
                  const pat = patients.find((p) => p.id === s.patient_id)
                  return (
                    <option key={s.id} value={s.id}>
                      #{s.latest_prediction?.id} · {pat?.external_code ?? `Pat ${s.patient_id}`} · {s.body_region} ({s.latest_prediction?.predicted_label})
                    </option>
                  )
                })
              )}
            </select>
          </div>

          <div className="field">
            <label htmlFor="val-lab">Same-Patient Blood Panel</label>
            <select
              id="val-lab"
              className="select"
              value={resolvedTestId ? String(resolvedTestId) : ''}
              onChange={(e) => setSelectedTestId(e.target.value)}
            >
              {matchingTests.length === 0 ? (
                <option value="">No matching blood tests</option>
              ) : (
                matchingTests.map((bt) => (
                  <option key={bt.id} value={bt.id}>
                    Lab #{bt.id} · {bt.test_date} ({bt.clinical_status})
                  </option>
                ))
              )}
            </select>
          </div>

          <div>
            <button type="submit" className="btn-glow" disabled={pairing}>
              <span>{pairing ? 'Pairing...' : 'Pair & validate'}</span>
              <ArrowRight />
            </button>
          </div>
        </form>
      </div>

      {/* KPI Strip */}
      <div className="kpi-strip">
        <div className="mini-stat">
          <span>Paired Comparisons</span>
          <strong>{evaluation?.total_paired_comparisons ?? 0}</strong>
        </div>
        <div className="mini-stat">
          <span>Accuracy</span>
          <strong>{fmtPct(evaluation?.accuracy)}</strong>
        </div>
        <div className="mini-stat">
          <span>Sensitivity (Recall)</span>
          <strong>{fmtPct(evaluation?.sensitivity_recall)}</strong>
        </div>
        <div className="mini-stat">
          <span>Specificity</span>
          <strong>{fmtPct(evaluation?.specificity)}</strong>
        </div>
        <div className="mini-stat">
          <span>F1 Score</span>
          <strong>{fmtPct(evaluation?.f1_score)}</strong>
        </div>
        <div className="mini-stat">
          <span>Hemoglobin Pearson r</span>
          <strong>{fmtCorr(evaluation?.hemoglobin_pearson_r)}</strong>
        </div>
      </div>

      <div className="ws__grid ws__grid--even">
        {/* Confusion Matrix */}
        <div className="card">
          <div className="card__head">
            <h3 className="card__title">Confusion Matrix</h3>
          </div>
          <div className="cm-grid">
            <div className="cm-cell">
              <span>True Positive</span>
              <strong>{evaluation?.confusion_matrix.tp ?? 0}</strong>
            </div>
            <div className="cm-cell">
              <span>False Positive</span>
              <strong>{evaluation?.confusion_matrix.fp ?? 0}</strong>
            </div>
            <div className="cm-cell">
              <span>False Negative</span>
              <strong>{evaluation?.confusion_matrix.fn ?? 0}</strong>
            </div>
            <div className="cm-cell">
              <span>True Negative</span>
              <strong>{evaluation?.confusion_matrix.tn ?? 0}</strong>
            </div>
          </div>
        </div>

        {/* Region Breakdown */}
        <div className="card">
          <div className="card__head">
            <h3 className="card__title">Performance by Body Region</h3>
          </div>
          {evaluation && Object.keys(evaluation.by_region).length > 0 ? (
            <div className="mini-stats">
              {Object.entries(evaluation.by_region).map(([reg, stats]) => (
                <div key={reg} className="mini-stat">
                  <span style={{ textTransform: 'capitalize' }}>{reg} ({stats.total} paired)</span>
                  <strong>{fmtPct(stats.accuracy)} acc</strong>
                </div>
              ))}
            </div>
          ) : (
            <p className="card__sub">Pair predictions with blood panels to unlock per-region metrics.</p>
          )}
        </div>
      </div>

      {/* Comparison Log */}
      <div className="card">
        <div className="card__head">
          <h3 className="card__title">Comparison Log ({comparisons.length})</h3>
        </div>
        {comparisons.length === 0 ? (
          <p className="card__sub">No paired validations recorded yet.</p>
        ) : (
          <div className="table-wrap">
            <table className="ws-table">
              <thead>
                <tr>
                  <th>ID</th>
                  <th>Region</th>
                  <th>Target</th>
                  <th>AI Prediction</th>
                  <th>Blood Ground Truth</th>
                  <th>Status</th>
                </tr>
              </thead>
              <tbody>
                {comparisons.map((c) => (
                  <tr key={c.id}>
                    <td>#{c.id}</td>
                    <td style={{ textTransform: 'capitalize' }}>{c.body_region}</td>
                    <td>{c.target_vitamin}</td>
                    <td>{c.predicted_label} ({(c.deficiency_probability * 100).toFixed(1)}%)</td>
                    <td>{c.ground_truth_label}</td>
                    <td>
                      <span className={`chip ${c.is_concordant ? 'chip--ok' : 'chip--danger'}`}>
                        {c.is_concordant ? 'Concordant' : 'Discordant'}
                      </span>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </div>
    </div>
  )
}
