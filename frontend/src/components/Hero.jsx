import ParticleScene from './ParticleScene.jsx'
import { ArrowRight, PulseIcon } from './icons.jsx'

export default function Hero({ health, evaluation, user, onStartScreening }) {
  const accuracyText =
    evaluation && evaluation.accuracy !== null
      ? `${Math.round(evaluation.accuracy * 100)}% lab concordance`
      : health
        ? `API online · ${health.trained_cnn_checkpoints.length} CNN checkpoints`
        : 'MobileNetV2 & ResNet50'

  return (
    <section className="hero">
      <ParticleScene />

      <div className="hero__content">
        <h1 className="hero__title">
          <span className="hero__line-1">
            <span className="hero__stroke">Screen</span>
            <span className="hero__orb" aria-hidden="true" />
          </span>
          <span className="hero__solid">Visible</span>
          <span className="hero__solid">Signs</span>
        </h1>

        <p className="hero__lede">
          We build <strong>non-invasive AI screening</strong> at the intersection between{' '}
          <strong>computer vision</strong> and <strong>clinical blood labs</strong>, helping detect
          iron, B12, folate, biotin, and zinc signals from nails, tongue, eyes, and skin.
        </p>

        <div className="hero__cta-row">
          <button type="button" className="btn-glow" onClick={onStartScreening}>
            <span>{user ? 'Open Screening Studio' : 'Start Screening'}</span>
            <ArrowRight />
          </button>

          <a
            href="#workspace"
            className="btn-outline"
            onClick={(e) => {
              e.preventDefault()
              onStartScreening()
            }}
          >
            {user ? `Signed in as ${user.role}` : 'Clinician & Patient Login'}
          </a>
        </div>
      </div>

      <div className="hero__status-pill">
        <span className="hero__status-badge" aria-hidden="true">
          <PulseIcon />
        </span>
        <span>{accuracyText}</span>
      </div>

      <div className="hero__hint">Move cursor to orbit · Scroll to screen</div>
    </section>
  )
}
