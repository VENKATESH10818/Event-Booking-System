import { Link, Navigate, useLocation } from 'react-router-dom';
import { useAuth } from '../context/AuthContext';
import type { UserRole } from '../types/api';

interface ProtectedRouteProps {
  allowedRoles?: UserRole[];
  children: React.ReactNode;
}

export function ProtectedRoute({ allowedRoles, children }: ProtectedRouteProps) {
  const { user, token, isLoading } = useAuth();
  const location = useLocation();

  if (isLoading) {
    return (
      <div className="state-card" role="status">
        <div className="spinner" aria-hidden="true" />
        <p>Verifying your session…</p>
      </div>
    );
  }

  if (!token || !user) {
    return <Navigate to="/login" replace state={{ from: location.pathname }} />;
  }

  if (allowedRoles && !allowedRoles.includes(user.role)) {
    return (
      <section className="card error-state-card" aria-labelledby="forbidden-heading">
        <h1 id="forbidden-heading">Access Restricted</h1>
        <p>
          Your account role (<strong>{user.role}</strong>) does not have permission to access this
          page.
        </p>
        <div className="actions-row">
          <Link to="/" className="btn btn-primary">
            Back to Events
          </Link>
        </div>
      </section>
    );
  }

  return <>{children}</>;
}
