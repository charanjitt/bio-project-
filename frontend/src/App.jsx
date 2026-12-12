import { useCallback, useEffect, useState } from 'react'
import { api, authStorage } from './lib/api.js'
import AuthPanel from './components/AuthPanel.jsx'
import Hero from './components/Hero.jsx'
import LabsPanel from './components/LabsPanel.jsx'
import Navbar from './components/Navbar.jsx'
import ScreeningPanel from './components/ScreeningPanel.jsx'
import ValidationPanel from './components/ValidationPanel.jsx'

export default function App() {
  const [activeTab, setActiveTab] = useState('overview')
  const [user, setUser] = useState(null)
  const [authChecking, setAuthChecking] = useState(true)

  const [health, setHealth] = useState(null)
  const [apiError, setApiError] = useState(null)
  const [patients, setPatients] = useState([])
  const [samples, setSamples] = useState([])
  const [bloodTests, setBloodTests] = useState([])
  const [comparisons, setComparisons] = useState([])
  const [evaluation, setEvaluation] = useState(null)

  const handleLogout = useCallback(() => {
    authStorage.setToken(null)
    setUser(null)
    setPatients([])
    setSamples([])
    setBloodTests([])
    setComparisons([])
    setEvaluation(null)
    setActiveTab('overview')
  }, [])

  useEffect(() => {
    authStorage.onUnauthorized(() => {
      handleLogout()
    })
    return () => authStorage.onUnauthorized(null)
  }, [handleLogout])

  const loadWorkspaceData = useCallback(async (currentUser) => {
    try {
      const [h, p, s, bt, cmp] = await Promise.all([
        api.health(),
        api.listPatients(),
        api.listSamples(),
        api.listBloodTests(),
        api.listComparisons(),
      ])
      setHealth(h)
      setPatients(p)
      setSamples(s)
      setBloodTests(bt)
      setComparisons(cmp)

      if (currentUser.role === 'clinician') {
        const ev = await api.getEvaluation()
        setEvaluation(ev)
      } else {
        setEvaluation(null)
      }
      setApiError(null)
    } catch (err) {
      setApiError(
        err instanceof Error
          ? `Backend unreachable: ${err.message}. Start FastAPI on port 8000.`
          : 'Backend unreachable.',
      )
    }
  }, [])

  useEffect(() => {
    async function bootstrap() {
      try {
        const h = await api.health()
        setHealth(h)
        setApiError(null)
      } catch (err) {
        setApiError(
          err instanceof Error
            ? `Backend unreachable: ${err.message}. Start FastAPI on port 8000.`
            : 'Backend unreachable.',
        )
      }

      if (authStorage.getToken()) {
        try {
          const me = await api.me()
          setUser(me)
          await loadWorkspaceData(me)
        } catch {
          authStorage.setToken(null)
          setUser(null)
        }
      }
      setAuthChecking(false)
    }
    void bootstrap()
  }, [loadWorkspaceData])

  function navigateTo(tabId) {
    setActiveTab(tabId)
    if (tabId === 'overview') {
      document.getElementById('main')?.scrollIntoView({ behavior: 'smooth' })
    } else {
      document.getElementById('workspace')?.scrollIntoView({ behavior: 'smooth' })
    }
  }

  async function handleAuthenticated(loggedInUser) {
    setUser(loggedInUser)
    setActiveTab('screening')
    await loadWorkspaceData(loggedInUser)
  }

  const workspacePanel = activeTab === 'overview' ? 'screening' : activeTab

  return (
    <>
      <a className="skip-link" href="#main">Skip to content</a>
      <Navbar
        activeTab={activeTab}
        user={user}
        onNavigate={navigateTo}
        onLogout={handleLogout}
      />

      <main id="main">
        <Hero
          health={health}
          evaluation={evaluation}
          user={user}
          onStartScreening={() => navigateTo('screening')}
        />

        <section id="workspace" className="workspace">
          <div className="ws__container">
            <div className="ws__header">
              <div>
                <div className="ws__eyebrow">Clinical AI Console</div>
                <h2 className="ws__title">Vitamin Deficiency Workspace</h2>
              </div>

              {user && (
                <div className="ws__tabs" role="tablist" aria-label="Workspace panels">
                  <button
                    type="button"
                    className={`ws__tab ${workspacePanel === 'screening' ? 'is-active' : ''}`}
                    onClick={() => setActiveTab('screening')}
                  >
                    Image Screening
                  </button>
                  <button
                    type="button"
                    className={`ws__tab ${workspacePanel === 'labs' ? 'is-active' : ''}`}
                    onClick={() => setActiveTab('labs')}
                  >
                    {user.role === 'clinician' ? 'Patients & Labs' : 'My Profile & Labs'}
                  </button>
                  {user.role === 'clinician' && (
                    <button
                      type="button"
                      className={`ws__tab ${workspacePanel === 'validation' ? 'is-active' : ''}`}
                      onClick={() => setActiveTab('validation')}
                    >
                      Blood-Test Validation
                    </button>
                  )}
                </div>
              )}
            </div>

            {apiError && (
              <div className="ws__alert">
                {apiError} Run <code>.venv/bin/python scripts/run_dev.py</code> in the workspace root.
              </div>
            )}

            {authChecking ? (
              <p className="card__sub">Verifying session...</p>
            ) : !user ? (
              <AuthPanel onAuthenticated={handleAuthenticated} />
            ) : (
              <>
                {workspacePanel === 'screening' && (
                  <ScreeningPanel
                    userRole={user.role}
                    patients={patients}
                    samples={samples}
                    onRefresh={() => loadWorkspaceData(user)}
                  />
                )}
                {workspacePanel === 'labs' && (
                  <LabsPanel
                    userRole={user.role}
                    patients={patients}
                    bloodTests={bloodTests}
                    onRefresh={() => loadWorkspaceData(user)}
                  />
                )}
                {workspacePanel === 'validation' && user.role === 'clinician' && (
                  <ValidationPanel
                    patients={patients}
                    samples={samples}
                    bloodTests={bloodTests}
                    comparisons={comparisons}
                    evaluation={evaluation}
                    onRefresh={() => loadWorkspaceData(user)}
                  />
                )}
              </>
            )}
          </div>
        </section>
      </main>
    </>
  )
}
