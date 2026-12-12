import { useEffect, useState } from 'react'
import { Close, Menu } from './icons.jsx'

export default function Navbar({ activeTab, user, onNavigate, onLogout }) {
  const [open, setOpen] = useState(false)

  const links = user?.role === 'patient'
    ? [
        { id: 'overview', label: 'Overview' },
        { id: 'screening', label: 'Screening' },
        { id: 'labs', label: 'My Profile & Labs' },
      ]
    : [
        { id: 'overview', label: 'Overview' },
        { id: 'screening', label: 'Screening' },
        { id: 'labs', label: 'Patients & Labs' },
        { id: 'validation', label: 'Validation' },
      ]

  useEffect(() => {
    document.body.style.overflow = open ? 'hidden' : ''
    return () => { document.body.style.overflow = '' }
  }, [open])

  function handleSelect(id) {
    setOpen(false)
    onNavigate(id)
  }

  return (
    <header className="nav">
      <a
        className="nav__brand"
        href="#main"
        onClick={(e) => {
          e.preventDefault()
          handleSelect('overview')
        }}
      >
        <span className="nav__brand-dot" aria-hidden="true" />
        <span>VITASCAN</span>
      </a>

      <div className="nav__right">
        <nav aria-label="Primary">
          <ul className="nav__links">
            {links.map((link) => (
              <li key={link.id}>
                <a
                  href={link.id === 'overview' ? '#main' : '#workspace'}
                  className={activeTab === link.id ? 'is-active' : ''}
                  onClick={(e) => {
                    e.preventDefault()
                    handleSelect(link.id)
                  }}
                >
                  {link.label}
                </a>
              </li>
            ))}
            {user ? (
              <li>
                <button type="button" onClick={onLogout}>
                  Sign out
                </button>
              </li>
            ) : (
              <li>
                <a
                  href="#workspace"
                  onClick={(e) => {
                    e.preventDefault()
                    handleSelect('screening')
                  }}
                >
                  Sign in
                </a>
              </li>
            )}
          </ul>
        </nav>

        {user && (
          <span className="nav__user">
            {user.full_name} · {user.role}
          </span>
        )}

        <button
          className="nav__burger"
          type="button"
          aria-label={open ? 'Close menu' : 'Open menu'}
          aria-expanded={open}
          onClick={() => setOpen((v) => !v)}
        >
          {open ? <Close /> : <Menu />}
        </button>
      </div>

      {open && (
        <div className="nav__drawer">
          <ul>
            {links.map((link) => (
              <li key={link.id}>
                <a
                  href={link.id === 'overview' ? '#main' : '#workspace'}
                  onClick={(e) => {
                    e.preventDefault()
                    handleSelect(link.id)
                  }}
                >
                  {link.label}
                </a>
              </li>
            ))}
          </ul>
          {user ? (
            <button
              type="button"
              className="btn-glow"
              style={{ width: '100%', justifyContent: 'center' }}
              onClick={() => {
                setOpen(false)
                onLogout()
              }}
            >
              Sign Out ({user.full_name})
            </button>
          ) : (
            <a
              href="#workspace"
              className="btn-glow"
              style={{ width: '100%', justifyContent: 'center' }}
              onClick={(e) => {
                e.preventDefault()
                handleSelect('screening')
              }}
            >
              Sign In / Register
            </a>
          )}
        </div>
      )}
    </header>
  )
}
