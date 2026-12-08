import { useState, type FormEvent } from 'react';
import { Link, useNavigate } from 'react-router-dom';
import { formatApiError } from '../api/client';
import { AlertBanner } from '../components/AlertBanner';
import { useAuth } from '../context/AuthContext';

export function RegisterPage() {
  const { register, login } = useAuth();
  const navigate = useNavigate();

  const [fullName, setFullName] = useState('');
  const [email, setEmail] = useState('');
  const [password, setPassword] = useState('');
  const [confirmPassword, setConfirmPassword] = useState('');
  const [touched, setTouched] = useState<Record<string, boolean>>({});
  const [submitting, setSubmitting] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const nameError =
    touched.fullName && fullName.trim().length === 0 ? 'Full name is required.' : null;
  const emailError =
    touched.email && !/^[^\s@]+@[^\s@]+\.[^\s@]+$/.test(email.trim())
      ? 'Enter a valid email address.'
      : null;
  const passwordError =
    touched.password && password.length < 8
      ? 'Password must be at least 8 characters.'
      : null;
  const confirmError =
    touched.confirmPassword && confirmPassword !== password
      ? 'Passwords do not match.'
      : null;

  const handleSubmit = async (e: FormEvent) => {
    e.preventDefault();
    setTouched({ fullName: true, email: true, password: true, confirmPassword: true });
    setError(null);

    if (
      fullName.trim().length === 0 ||
      !/^[^\s@]+@[^\s@]+\.[^\s@]+$/.test(email.trim()) ||
      password.length < 8 ||
      confirmPassword !== password
    ) {
      return;
    }

    setSubmitting(true);
    try {
      await register({
        full_name: fullName.trim(),
        email: email.trim(),
        password,
      });
      await login({ email: email.trim(), password });
      navigate('/', { replace: true });
    } catch (err) {
      setError(formatApiError(err));
    } finally {
      setSubmitting(false);
    }
  };

  return (
    <section className="auth-container" aria-labelledby="register-heading">
      <div className="card auth-card">
        <h1 id="register-heading">Create Account</h1>
        <p className="muted">
          Public registration creates a customer account. Organizer accounts are provisioned via the
          server CLI.
        </p>

        {error && (
          <AlertBanner variant="error" onDismiss={() => setError(null)}>
            {error}
          </AlertBanner>
        )}

        <form onSubmit={handleSubmit} noValidate>
          <div className="form-group">
            <label htmlFor="reg-name">
              Full Name <span aria-hidden="true">*</span>
            </label>
            <input
              id="reg-name"
              name="full_name"
              type="text"
              autoComplete="name"
              required
              maxLength={200}
              value={fullName}
              aria-invalid={nameError ? 'true' : undefined}
              aria-describedby={nameError ? 'reg-name-error' : undefined}
              onBlur={() => setTouched((p) => ({ ...p, fullName: true }))}
              onChange={(e) => setFullName(e.target.value)}
            />
            {nameError && (
              <span id="reg-name-error" className="field-error">
                {nameError}
              </span>
            )}
          </div>

          <div className="form-group">
            <label htmlFor="reg-email">
              Email <span aria-hidden="true">*</span>
            </label>
            <input
              id="reg-email"
              name="email"
              type="email"
              autoComplete="email"
              autoCorrect="off"
              autoCapitalize="none"
              spellCheck={false}
              required
              value={email}
              aria-invalid={emailError ? 'true' : undefined}
              aria-describedby={emailError ? 'reg-email-error' : undefined}
              onBlur={() => setTouched((p) => ({ ...p, email: true }))}
              onChange={(e) => setEmail(e.target.value)}
            />
            {emailError && (
              <span id="reg-email-error" className="field-error">
                {emailError}
              </span>
            )}
          </div>

          <div className="form-group">
            <label htmlFor="reg-password">
              Password <span aria-hidden="true">*</span>
            </label>
            <span id="reg-password-hint" className="field-hint">
              Minimum 8 characters.
            </span>
            <input
              id="reg-password"
              name="password"
              type="password"
              autoComplete="new-password"
              minLength={8}
              maxLength={128}
              required
              value={password}
              aria-invalid={passwordError ? 'true' : undefined}
              aria-describedby={
                passwordError ? 'reg-password-hint reg-password-error' : 'reg-password-hint'
              }
              onBlur={() => setTouched((p) => ({ ...p, password: true }))}
              onChange={(e) => setPassword(e.target.value)}
            />
            {passwordError && (
              <span id="reg-password-error" className="field-error">
                {passwordError}
              </span>
            )}
          </div>

          <div className="form-group">
            <label htmlFor="reg-confirm">
              Confirm Password <span aria-hidden="true">*</span>
            </label>
            <input
              id="reg-confirm"
              name="confirm_password"
              type="password"
              autoComplete="new-password"
              required
              value={confirmPassword}
              aria-invalid={confirmError ? 'true' : undefined}
              aria-describedby={confirmError ? 'reg-confirm-error' : undefined}
              onBlur={() => setTouched((p) => ({ ...p, confirmPassword: true }))}
              onChange={(e) => setConfirmPassword(e.target.value)}
            />
            {confirmError && (
              <span id="reg-confirm-error" className="field-error">
                {confirmError}
              </span>
            )}
          </div>

          <button type="submit" className="btn btn-primary btn-block" disabled={submitting}>
            {submitting ? 'Creating account…' : 'Create Customer Account'}
          </button>
        </form>

        <p className="auth-footer">
          Already registered? <Link to="/login">Sign in</Link>
        </p>
      </div>
    </section>
  );
}
