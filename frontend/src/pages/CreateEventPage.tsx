import { useState, type FormEvent } from 'react';
import { Link, useNavigate } from 'react-router-dom';
import { formatApiError } from '../api/client';
import { createEvent } from '../api/events';
import { AlertBanner } from '../components/AlertBanner';
import { useAuth } from '../context/AuthContext';
import { localDateTimeToIso } from '../utils/format';

export function CreateEventPage() {
  const { token } = useAuth();
  const navigate = useNavigate();

  const [title, setTitle] = useState('');
  const [venue, setVenue] = useState('');
  const [description, setDescription] = useState('');
  const [startsAt, setStartsAt] = useState('');
  const [endsAt, setEndsAt] = useState('');
  const [capacity, setCapacity] = useState('50');
  const [isActive, setIsActive] = useState(true);
  const [touched, setTouched] = useState<Record<string, boolean>>({});
  const [submitting, setSubmitting] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const capNum = Number(capacity);
  const startIso = localDateTimeToIso(startsAt);
  const endIso = localDateTimeToIso(endsAt);

  const titleError =
    touched.title && title.trim().length === 0 ? 'Event title is required.' : null;
  const capacityError =
    touched.capacity && (!Number.isInteger(capNum) || capNum < 1 || capNum > 1_000_000)
      ? 'Capacity must be a whole number between 1 and 1,000,000.'
      : null;
  const datesError =
    startIso && endIso && Date.parse(endIso) <= Date.parse(startIso)
      ? 'End date/time must be later than start date/time.'
      : null;

  const handleSubmit = async (e: FormEvent) => {
    e.preventDefault();
    setTouched({ title: true, capacity: true });
    setError(null);

    if (
      !token ||
      title.trim().length === 0 ||
      !Number.isInteger(capNum) ||
      capNum < 1 ||
      capNum > 1_000_000 ||
      (startIso && endIso && Date.parse(endIso) <= Date.parse(startIso))
    ) {
      return;
    }

    setSubmitting(true);
    try {
      const created = await createEvent(
        {
          title: title.trim(),
          venue: venue.trim() || null,
          description: description.trim() || null,
          starts_at: startIso,
          ends_at: endIso,
          capacity: capNum,
          is_active: isActive,
        },
        token,
      );
      navigate(`/events/${created.id}`);
    } catch (err) {
      setError(formatApiError(err));
    } finally {
      setSubmitting(false);
    }
  };

  return (
    <section className="form-container" aria-labelledby="create-event-heading">
      <div className="breadcrumb">
        <Link to="/">← Back to Events</Link>
      </div>

      <div className="card">
        <h1 id="create-event-heading">Create Event</h1>
        <p className="muted">
          Set a fixed seat capacity. All seat holds and confirmed bookings are validated atomically
          against this capacity in PostgreSQL.
        </p>

        {error && (
          <AlertBanner variant="error" onDismiss={() => setError(null)}>
            {error}
          </AlertBanner>
        )}

        <form onSubmit={handleSubmit} noValidate>
          <div className="form-group">
            <label htmlFor="ev-title">
              Event Title <span aria-hidden="true">*</span>
            </label>
            <input
              id="ev-title"
              name="title"
              type="text"
              required
              maxLength={200}
              value={title}
              aria-invalid={titleError ? 'true' : undefined}
              aria-describedby={titleError ? 'ev-title-error' : undefined}
              onBlur={() => setTouched((p) => ({ ...p, title: true }))}
              onChange={(e) => setTitle(e.target.value)}
            />
            {titleError && (
              <span id="ev-title-error" className="field-error">
                {titleError}
              </span>
            )}
          </div>

          <div className="form-grid-2">
            <div className="form-group">
              <label htmlFor="ev-venue">Venue</label>
              <input
                id="ev-venue"
                name="venue"
                type="text"
                maxLength={200}
                value={venue}
                onChange={(e) => setVenue(e.target.value)}
              />
            </div>

            <div className="form-group">
              <label htmlFor="ev-capacity">
                Seat Capacity <span aria-hidden="true">*</span>
              </label>
              <input
                id="ev-capacity"
                name="capacity"
                type="number"
                min={1}
                max={1000000}
                step={1}
                required
                value={capacity}
                aria-invalid={capacityError ? 'true' : undefined}
                aria-describedby={capacityError ? 'ev-capacity-error' : undefined}
                onBlur={() => setTouched((p) => ({ ...p, capacity: true }))}
                onChange={(e) => setCapacity(e.target.value)}
              />
              {capacityError && (
                <span id="ev-capacity-error" className="field-error">
                  {capacityError}
                </span>
              )}
            </div>
          </div>

          <div className="form-grid-2">
            <div className="form-group">
              <label htmlFor="ev-starts">Starts At</label>
              <input
                id="ev-starts"
                name="starts_at"
                type="datetime-local"
                value={startsAt}
                onChange={(e) => setStartsAt(e.target.value)}
              />
            </div>

            <div className="form-group">
              <label htmlFor="ev-ends">Ends At</label>
              <input
                id="ev-ends"
                name="ends_at"
                type="datetime-local"
                value={endsAt}
                aria-invalid={datesError ? 'true' : undefined}
                aria-describedby={datesError ? 'ev-dates-error' : undefined}
                onChange={(e) => setEndsAt(e.target.value)}
              />
            </div>
          </div>
          {datesError && (
            <p id="ev-dates-error" className="field-error" style={{ marginBottom: '1rem' }}>
              {datesError}
            </p>
          )}

          <div className="form-group">
            <label htmlFor="ev-description">Description</label>
            <textarea
              id="ev-description"
              name="description"
              rows={4}
              maxLength={5000}
              value={description}
              onChange={(e) => setDescription(e.target.value)}
            />
          </div>

          <div className="form-group">
            <label className="checkbox-inline" htmlFor="ev-active">
              <input
                id="ev-active"
                name="is_active"
                type="checkbox"
                checked={isActive}
                onChange={(e) => setIsActive(e.target.checked)}
              />
              <span>Publish immediately (active for customer holds)</span>
            </label>
          </div>

          <div className="actions-row">
            <button type="submit" className="btn btn-primary" disabled={submitting}>
              {submitting ? 'Creating Event…' : 'Create Event'}
            </button>
            <Link to="/" className="btn btn-secondary">
              Cancel
            </Link>
          </div>
        </form>
      </div>
    </section>
  );
}
