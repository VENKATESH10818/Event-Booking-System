import { useState, type ReactNode } from 'react';
import { Link, NavLink, useNavigate } from 'react-router-dom';
import { useAuth } from '../context/AuthContext';
import { AlertBanner } from './AlertBanner';
import { StatusBadge } from './StatusBadge';

export function Layout({ children }: { children: ReactNode }) {
  const { user, logout, sessionNotice, clearSessionNotice } = useAuth();
  const [menuOpen, setMenuOpen] = useState(false);
  const navigate = useNavigate();

  const handleLogout = () => {
    logout();
    setMenuOpen(false);
    navigate('/');
  };

  return (
    <div className="app-shell">
      <a href="#main-content" className="skip-link">
        Skip to main content
      </a>

      <header className="site-header">
        <div className="container header-inner">
          <Link to="/" className="brand" onClick={() => setMenuOpen(false)}>
            <span className="brand-mark" aria-hidden="true">
              EB
            </span>
            <span className="brand-text">EventBooking</span>
          </Link>

          <button
            type="button"
            className="btn btn-ghost menu-toggle"
            aria-expanded={menuOpen}
            aria-controls="primary-nav"
            onClick={() => setMenuOpen((open) => !open)}
          >
            {menuOpen ? 'Close Menu' : 'Menu'}
          </button>

          <nav
            id="primary-nav"
            aria-label="Primary"
            className={`primary-nav ${menuOpen ? 'is-open' : ''}`}
          >
            <div className="nav-links">
              <NavLink
                to="/"
                end
                className={({ isActive }) => `nav-link ${isActive ? 'is-active' : ''}`}
                onClick={() => setMenuOpen(false)}
              >
                Events
              </NavLink>

              {user?.role === 'customer' && (
                <NavLink
                  to="/my-bookings"
                  className={({ isActive }) => `nav-link ${isActive ? 'is-active' : ''}`}
                  onClick={() => setMenuOpen(false)}
                >
                  My Bookings
                </NavLink>
              )}

              {user?.role === 'organizer' && (
                <NavLink
                  to="/organizer/events/new"
                  className={({ isActive }) => `nav-link ${isActive ? 'is-active' : ''}`}
                  onClick={() => setMenuOpen(false)}
                >
                  Create Event
                </NavLink>
              )}
            </div>

            <div className="nav-auth">
              {user ? (
                <div className="user-pill">
                  <span className="user-name">{user.full_name}</span>
                  <StatusBadge status={user.role} />
                  <button
                    type="button"
                    className="btn btn-secondary btn-sm"
                    onClick={handleLogout}
                  >
                    Sign Out
                  </button>
                </div>
              ) : (
                <div className="auth-links">
                  <Link
                    to="/login"
                    className="btn btn-ghost btn-sm"
                    onClick={() => setMenuOpen(false)}
                  >
                    Sign In
                  </Link>
                  <Link
                    to="/register"
                    className="btn btn-primary btn-sm"
                    onClick={() => setMenuOpen(false)}
                  >
                    Register
                  </Link>
                </div>
              )}
            </div>
          </nav>
        </div>
      </header>

      <main id="main-content" className="container main-content">
        {sessionNotice && (
          <div className="session-notice-wrap">
            <AlertBanner variant="warning" onDismiss={clearSessionNotice}>
              {sessionNotice}
            </AlertBanner>
          </div>
        )}
        {children}
      </main>

      <footer className="site-footer">
        <div className="container footer-inner">
          <p>Event Booking System — Transactional PostgreSQL seat reservation engine</p>
        </div>
      </footer>
    </div>
  );
}
