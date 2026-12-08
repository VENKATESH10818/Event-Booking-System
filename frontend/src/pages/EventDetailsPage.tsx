import { useCallback, useEffect, useState, type FormEvent } from 'react';
import { Link, useParams } from 'react-router-dom';
import { cancelHold, confirmHold, createHold, listMyReservations } from '../api/bookings';
import { ApiError, formatApiError } from '../api/client';
import { getEvent, getEventAvailability, updateEvent } from '../api/events';
import { AlertBanner } from '../components/AlertBanner';
import { HoldCountdown } from '../components/HoldCountdown';
import { StatusBadge } from '../components/StatusBadge';
import { useAuth } from '../context/AuthContext';
import type { Booking, EventAvailability, EventItem, Reservation } from '../types/api';
import { formatDateTime, localDateTimeToIso, toLocalDateTimeInputValue } from '../utils/format';
import {
  clearIdempotencyKey,
  confirmScopeKey,
  getOrCreateIdempotencyKey,
  holdScopeKey,
  rotateIdempotencyKey,
} from '../utils/idempotency';

export function EventDetailsPage() {
  const { eventId: rawId } = useParams();
  const eventId = Number(rawId);
  const { user, token } = useAuth();

  const [event, setEvent] = useState<EventItem | null>(null);
  const [availability, setAvailability] = useState<EventAvailability | null>(null);
  const [loading, setLoading] = useState(true);
  const [availLoading, setAvailLoading] = useState(false);
  const [pageError, setPageError] = useState<string | null>(null);

  // Customer hold & booking state
  const [seatsInput, setSeatsInput] = useState('1');
  const [seatsError, setSeatsError] = useState<string | null>(null);
  const [holdSubmitting, setHoldSubmitting] = useState(false);
  const [holdError, setHoldError] = useState<string | null>(null);
  const [canRetryHold, setCanRetryHold] = useState(false);
  const [holdConflictKey, setHoldConflictKey] = useState(false);
  const [activeHoldKey, setActiveHoldKey] = useState<string | null>(null);

  const [activeHold, setActiveHold] = useState<Reservation | null>(null);
  const [holdExpiredLocally, setHoldExpiredLocally] = useState(false);
  const [confirmSubmitting, setConfirmSubmitting] = useState(false);
  const [cancelSubmitting, setCancelSubmitting] = useState(false);
  const [actionError, setActionError] = useState<string | null>(null);
  const [canRetryConfirm, setCanRetryConfirm] = useState(false);
  const [confirmedBooking, setConfirmedBooking] = useState<Booking | null>(null);
  const [statusMessage, setStatusMessage] = useState<string | null>(null);

  // Organizer edit state
  const [editTitle, setEditTitle] = useState('');
  const [editVenue, setEditVenue] = useState('');
  const [editDescription, setEditDescription] = useState('');
  const [editStartsAt, setEditStartsAt] = useState('');
  const [editEndsAt, setEditEndsAt] = useState('');
  const [editCapacity, setEditCapacity] = useState('');
  const [editActive, setEditActive] = useState(true);
  const [editSubmitting, setEditSubmitting] = useState(false);
  const [editError, setEditError] = useState<string | null>(null);
  const [editSuccess, setEditSuccess] = useState<string | null>(null);

  const syncEditForm = useCallback((ev: EventItem) => {
    setEditTitle(ev.title);
    setEditVenue(ev.venue ?? '');
    setEditDescription(ev.description ?? '');
    setEditStartsAt(toLocalDateTimeInputValue(ev.starts_at));
    setEditEndsAt(toLocalDateTimeInputValue(ev.ends_at));
    setEditCapacity(String(ev.capacity));
    setEditActive(ev.is_active);
  }, []);

  const refreshAvailability = useCallback(async () => {
    if (!token || !Number.isInteger(eventId) || eventId <= 0) return;
    setAvailLoading(true);
    try {
      const avail = await getEventAvailability(eventId, token);
      setAvailability(avail);
    } catch {
      // Avoid overwriting main errors if availability refresh fails transiently.
    } finally {
      setAvailLoading(false);
    }
  }, [eventId, token]);

  const loadAll = useCallback(async () => {
    if (!Number.isInteger(eventId) || eventId <= 0) {
      setPageError('Invalid event ID.');
      setLoading(false);
      return;
    }

    setLoading(true);
    setPageError(null);
    try {
      const ev = await getEvent(eventId);
      setEvent(ev);
      syncEditForm(ev);

      if (token) {
        const avail = await getEventAvailability(eventId, token);
        setAvailability(avail);
      } else {
        setAvailability(null);
      }

      if (token && user?.role === 'customer') {
        const resList = await listMyReservations(token);
        const existingPending = resList.items.find(
          (r) =>
            r.event_id === eventId &&
            r.status === 'pending' &&
            Date.parse(r.expires_at) > Date.now(),
        );
        setActiveHold(existingPending ?? null);
        setHoldExpiredLocally(false);
      } else {
        setActiveHold(null);
      }
    } catch (err) {
      setPageError(formatApiError(err));
    } finally {
      setLoading(false);
    }
  }, [eventId, token, user?.role, syncEditForm]);

  useEffect(() => {
    void loadAll();
  }, [loadAll]);

  const parsedSeats = Number(seatsInput);
  const validateSeats = (): number | null => {
    if (!Number.isInteger(parsedSeats) || parsedSeats < 1) {
      setSeatsError('Enter a whole number of at least 1 seat.');
      return null;
    }
    if (parsedSeats > 500) {
      setSeatsError('A single hold cannot exceed 500 seats.');
      return null;
    }
    if (availability && parsedSeats > availability.available_seats) {
      setSeatsError(`Only ${availability.available_seats} seat(s) currently available.`);
      return null;
    }
    setSeatsError(null);
    return parsedSeats;
  };

  const executeCreateHold = async (forceFreshKey = false) => {
    if (!user || !token || !event) return;
    const validSeats = validateSeats();
    if (validSeats === null) return;

    const scope = holdScopeKey(user.id, event.id, validSeats);
    const idempotencyKey = forceFreshKey
      ? rotateIdempotencyKey(scope)
      : getOrCreateIdempotencyKey(scope);

    setActiveHoldKey(idempotencyKey);
    setHoldSubmitting(true);
    setHoldError(null);
    setCanRetryHold(false);
    setHoldConflictKey(false);
    setStatusMessage(null);
    setConfirmedBooking(null);

    try {
      const reservation = await createHold(event.id, validSeats, token, idempotencyKey);
      clearIdempotencyKey(scope);
      setActiveHoldKey(null);
      setActiveHold(reservation);
      setHoldExpiredLocally(Date.parse(reservation.expires_at) <= Date.now());
      setStatusMessage(
        `Held ${reservation.seats} seat(s). Confirm your booking before the countdown reaches 00:00.`,
      );
      await refreshAvailability();
    } catch (err) {
      const msg = formatApiError(err);
      setHoldError(msg);
      if (err instanceof ApiError) {
        if (err.isNetworkError || err.status >= 500) {
          setCanRetryHold(true);
        } else if (err.status === 409) {
          if (msg.toLowerCase().includes('idempotency')) {
            setHoldConflictKey(true);
          } else {
            // Insufficient inventory; clear key so next valid attempt is fresh
            clearIdempotencyKey(scope);
            setActiveHoldKey(null);
          }
          await refreshAvailability();
        }
      }
    } finally {
      setHoldSubmitting(false);
    }
  };

  const handleHoldSubmit = async (e: FormEvent) => {
    e.preventDefault();
    await executeCreateHold(false);
  };

  const handleConfirmHold = async () => {
    if (!user || !token || !activeHold) return;
    const scope = confirmScopeKey(user.id, activeHold.id);
    const idempotencyKey = getOrCreateIdempotencyKey(scope);

    setConfirmSubmitting(true);
    setActionError(null);
    setCanRetryConfirm(false);
    setStatusMessage(null);

    try {
      const booking = await confirmHold(activeHold.id, token, idempotencyKey);
      clearIdempotencyKey(scope);
      setConfirmedBooking(booking);
      setActiveHold(null);
      setStatusMessage(`Booking #${booking.id} confirmed for ${booking.seats} seat(s)!`);
      await refreshAvailability();
    } catch (err) {
      const msg = formatApiError(err);
      setActionError(msg);
      if (err instanceof ApiError) {
        if (err.isNetworkError || err.status >= 500) {
          setCanRetryConfirm(true);
        } else if (err.status === 409) {
          if (msg.toLowerCase().includes('expired')) {
            setHoldExpiredLocally(true);
            clearIdempotencyKey(scope);
          }
          await refreshAvailability();
        }
      }
    } finally {
      setConfirmSubmitting(false);
    }
  };

  const handleCancelHold = async () => {
    if (!user || !token || !activeHold || !event) return;
    setCancelSubmitting(true);
    setActionError(null);
    setStatusMessage(null);

    try {
      await cancelHold(event.id, activeHold.id, token);
      clearIdempotencyKey(confirmScopeKey(user.id, activeHold.id));
      setActiveHold(null);
      setHoldExpiredLocally(false);
      setStatusMessage('Hold cancelled and seats released back to availability.');
      await refreshAvailability();
    } catch (err) {
      setActionError(formatApiError(err));
      await refreshAvailability();
    } finally {
      setCancelSubmitting(false);
    }
  };

  const handleHoldExpire = useCallback(() => {
    if (user && activeHold) {
      clearIdempotencyKey(confirmScopeKey(user.id, activeHold.id));
    }
    setHoldExpiredLocally(true);
    void refreshAvailability();
  }, [user, activeHold, refreshAvailability]);

  const handleUpdateEvent = async (e: FormEvent) => {
    e.preventDefault();
    if (!token || !event) return;
    setEditError(null);
    setEditSuccess(null);

    const trimmedTitle = editTitle.trim();
    const cap = Number(editCapacity);
    const startIso = localDateTimeToIso(editStartsAt);
    const endIso = localDateTimeToIso(editEndsAt);

    if (!trimmedTitle) {
      setEditError('Event title is required.');
      return;
    }
    if (!Number.isInteger(cap) || cap < 1 || cap > 1_000_000) {
      setEditError('Capacity must be a whole number between 1 and 1,000,000.');
      return;
    }
    if (startIso && endIso && Date.parse(endIso) <= Date.parse(startIso)) {
      setEditError('End date/time must be later than start date/time.');
      return;
    }

    setEditSubmitting(true);
    try {
      const updated = await updateEvent(
        event.id,
        {
          title: trimmedTitle,
          venue: editVenue.trim() || null,
          description: editDescription.trim() || null,
          starts_at: startIso,
          ends_at: endIso,
          capacity: cap,
          is_active: editActive,
        },
        token,
      );
      setEvent(updated);
      syncEditForm(updated);
      setEditSuccess('Event updated.');
      await refreshAvailability();
    } catch (err) {
      setEditError(formatApiError(err));
    } finally {
      setEditSubmitting(false);
    }
  };

  if (loading) {
    return (
      <div className="state-card" role="status">
        <div className="spinner" aria-hidden="true" />
        <p>Loading event details…</p>
      </div>
    );
  }

  if (pageError || !event) {
    return (
      <section className="card error-state-card">
        <h1>Event Unavailable</h1>
        <p>{pageError || 'Event could not be found.'}</p>
        <div className="actions-row">
          <Link to="/" className="btn btn-primary">
            Back to Events
          </Link>
        </div>
      </section>
    );
  }

  const isOwnerOrganizer = user?.role === 'organizer' && user.id === event.organizer_id;
  const isHoldActive =
    activeHold !== null && activeHold.status === 'pending' && !holdExpiredLocally;

  return (
    <div className="details-stack">
      <div className="breadcrumb">
        <Link to="/">← Back to Events</Link>
      </div>

      <article className="card event-hero" aria-labelledby="event-detail-title">
        <div className="event-card-top">
          <StatusBadge status={event.is_active ? 'active' : 'inactive'} />
          <span className="capacity-chip">Capacity: {event.capacity} seats</span>
        </div>

        <h1 id="event-detail-title">{event.title}</h1>
        {event.description && <p className="lead-text">{event.description}</p>}

        <dl className="details-grid">
          <div>
            <dt>Venue</dt>
            <dd>{event.venue || 'Online / TBA'}</dd>
          </div>
          <div>
            <dt>Starts</dt>
            <dd>{formatDateTime(event.starts_at)}</dd>
          </div>
          <div>
            <dt>Ends</dt>
            <dd>{formatDateTime(event.ends_at)}</dd>
          </div>
          <div>
            <dt>Event ID</dt>
            <dd>#{event.id}</dd>
          </div>
        </dl>
      </article>

      {/* Seat Availability */}
      <section className="card" aria-labelledby="availability-heading">
        <div className="section-header">
          <h2 id="availability-heading">Live Seat Availability</h2>
          {token && (
            <button
              type="button"
              className="btn btn-secondary btn-sm"
              onClick={() => void refreshAvailability()}
              disabled={availLoading}
            >
              {availLoading ? 'Refreshing…' : 'Refresh'}
            </button>
          )}
        </div>

        {!token ? (
          <div className="inline-callout">
            <p>Sign in to view real-time available, held, and booked seat counts.</p>
            <Link to="/login" state={{ from: `/events/${event.id}` }} className="btn btn-primary btn-sm">
              Sign In
            </Link>
          </div>
        ) : availability ? (
          <div className="stats-grid">
            <div className="stat-box">
              <span className="stat-label">Available</span>
              <strong className={`stat-value ${availability.is_sold_out ? 'text-danger' : 'text-success'}`}>
                {availability.available_seats}
              </strong>
            </div>
            <div className="stat-box">
              <span className="stat-label">Active Holds</span>
              <strong className="stat-value">{availability.reserved_seats}</strong>
            </div>
            <div className="stat-box">
              <span className="stat-label">Confirmed</span>
              <strong className="stat-value">{availability.booked_seats}</strong>
            </div>
            <div className="stat-box">
              <span className="stat-label">Total Capacity</span>
              <strong className="stat-value">{availability.capacity}</strong>
            </div>
          </div>
        ) : (
          <p className="muted">Availability could not be loaded.</p>
        )}
      </section>

      {statusMessage && (
        <AlertBanner variant="success" onDismiss={() => setStatusMessage(null)}>
          {statusMessage}{' '}
          {confirmedBooking && (
            <Link to="/my-bookings" className="inline-link">
              View in My Bookings
            </Link>
          )}
        </AlertBanner>
      )}

      {/* Customer Booking Flow */}
      {user?.role === 'customer' && (
        <section className="card" aria-labelledby="booking-flow-heading">
          <h2 id="booking-flow-heading">Reserve Seats</h2>

          {!event.is_active && (
            <AlertBanner variant="warning">
              This event is currently inactive and is not accepting new seat holds.
            </AlertBanner>
          )}

          {activeHold ? (
            <div className="hold-panel">
              <div className="hold-panel-header">
                <div>
                  <h3>
                    Active Hold #{activeHold.id} — {activeHold.seats} seat(s)
                  </h3>
                  <p className="muted">Created {formatDateTime(activeHold.created_at)}</p>
                </div>
                <StatusBadge status={holdExpiredLocally ? 'expired' : activeHold.status} />
              </div>

              <div className="countdown-row">
                <span>Hold expires in:</span>
                <HoldCountdown expiresAt={activeHold.expires_at} onExpire={handleHoldExpire} />
              </div>

              {actionError && (
                <AlertBanner
                  variant="error"
                  action={
                    canRetryConfirm ? (
                      <button
                        type="button"
                        className="btn btn-secondary btn-sm"
                        onClick={() => void handleConfirmHold()}
                        disabled={confirmSubmitting}
                      >
                        Retry Confirmation
                      </button>
                    ) : undefined
                  }
                >
                  {actionError}
                </AlertBanner>
              )}

              {holdExpiredLocally ? (
                <div className="expired-box">
                  <p>
                    This temporary hold has expired and its seats have been released. Start a new
                    hold if seats are still available.
                  </p>
                  <button
                    type="button"
                    className="btn btn-secondary"
                    onClick={() => {
                      setActiveHold(null);
                      setHoldExpiredLocally(false);
                      setActionError(null);
                      void refreshAvailability();
                    }}
                  >
                    Start New Hold
                  </button>
                </div>
              ) : (
                <div className="actions-row">
                  <button
                    type="button"
                    className="btn btn-primary"
                    disabled={confirmSubmitting || cancelSubmitting || !isHoldActive}
                    onClick={() => void handleConfirmHold()}
                  >
                    {confirmSubmitting ? 'Confirming…' : 'Confirm Booking'}
                  </button>
                  <button
                    type="button"
                    className="btn btn-secondary"
                    disabled={confirmSubmitting || cancelSubmitting}
                    onClick={() => void handleCancelHold()}
                  >
                    {cancelSubmitting ? 'Cancelling…' : 'Release Hold'}
                  </button>
                </div>
              )}
            </div>
          ) : (
            <form onSubmit={handleHoldSubmit} noValidate>
              {holdError && (
                <AlertBanner
                  variant="error"
                  action={
                    canRetryHold ? (
                      <button
                        type="button"
                        className="btn btn-secondary btn-sm"
                        onClick={() => void executeCreateHold(false)}
                        disabled={holdSubmitting}
                      >
                        Retry Same Request
                      </button>
                    ) : holdConflictKey ? (
                      <button
                        type="button"
                        className="btn btn-secondary btn-sm"
                        onClick={() => void executeCreateHold(true)}
                        disabled={holdSubmitting}
                      >
                        Retry With Fresh Key
                      </button>
                    ) : undefined
                  }
                >
                  {holdError}
                </AlertBanner>
              )}

              <div className="form-row">
                <div className="form-group">
                  <label htmlFor="seat-quantity">
                    Number of Seats <span aria-hidden="true">*</span>
                  </label>
                  <span id="seat-quantity-hint" className="field-hint">
                    Select 1 to {availability ? Math.min(500, Math.max(1, availability.available_seats)) : 500} seats.
                  </span>
                  <input
                    id="seat-quantity"
                    name="seats"
                    type="number"
                    min={1}
                    max={500}
                    step={1}
                    required
                    disabled={!event.is_active || availability?.is_sold_out || holdSubmitting}
                    value={seatsInput}
                    aria-invalid={seatsError ? 'true' : undefined}
                    aria-describedby={
                      seatsError ? 'seat-quantity-hint seat-quantity-error' : 'seat-quantity-hint'
                    }
                    onChange={(e) => {
                      setSeatsInput(e.target.value);
                      setSeatsError(null);
                      setHoldError(null);
                      setCanRetryHold(false);
                    }}
                  />
                  {seatsError && (
                    <span id="seat-quantity-error" className="field-error">
                      {seatsError}
                    </span>
                  )}
                </div>
              </div>

              {activeHoldKey && (
                <p className="idem-note">
                  Active idempotency key preserved for retries: <code>{activeHoldKey}</code>
                </p>
              )}

              <button
                type="submit"
                className="btn btn-primary"
                disabled={!event.is_active || availability?.is_sold_out || holdSubmitting}
              >
                {availability?.is_sold_out
                  ? 'Sold Out'
                  : holdSubmitting
                    ? 'Creating Hold…'
                    : 'Place Temporary Seat Hold'}
              </button>
            </form>
          )}
        </section>
      )}

      {user?.role === 'organizer' && !isOwnerOrganizer && (
        <AlertBanner variant="info">
          Signed in as an organizer. Booking operations are restricted to customer accounts.
        </AlertBanner>
      )}

      {/* Organizer Event Management */}
      {isOwnerOrganizer && (
        <section className="card" aria-labelledby="manage-event-heading">
          <h2 id="manage-event-heading">Manage Event Settings</h2>
          <p className="muted">
            Capacity cannot be reduced below currently confirmed bookings plus active holds.
          </p>

          {editError && (
            <AlertBanner variant="error" onDismiss={() => setEditError(null)}>
              {editError}
            </AlertBanner>
          )}
          {editSuccess && (
            <AlertBanner variant="success" onDismiss={() => setEditSuccess(null)}>
              {editSuccess}
            </AlertBanner>
          )}

          <form onSubmit={handleUpdateEvent} noValidate>
            <div className="form-group">
              <label htmlFor="edit-title">
                Title <span aria-hidden="true">*</span>
              </label>
              <input
                id="edit-title"
                type="text"
                required
                maxLength={200}
                value={editTitle}
                onChange={(e) => setEditTitle(e.target.value)}
              />
            </div>

            <div className="form-grid-2">
              <div className="form-group">
                <label htmlFor="edit-venue">Venue</label>
                <input
                  id="edit-venue"
                  type="text"
                  maxLength={200}
                  value={editVenue}
                  onChange={(e) => setEditVenue(e.target.value)}
                />
              </div>

              <div className="form-group">
                <label htmlFor="edit-capacity">
                  Capacity <span aria-hidden="true">*</span>
                </label>
                <input
                  id="edit-capacity"
                  type="number"
                  min={1}
                  max={1000000}
                  required
                  value={editCapacity}
                  onChange={(e) => setEditCapacity(e.target.value)}
                />
              </div>
            </div>

            <div className="form-grid-2">
              <div className="form-group">
                <label htmlFor="edit-starts">Starts At</label>
                <input
                  id="edit-starts"
                  type="datetime-local"
                  value={editStartsAt}
                  onChange={(e) => setEditStartsAt(e.target.value)}
                />
              </div>

              <div className="form-group">
                <label htmlFor="edit-ends">Ends At</label>
                <input
                  id="edit-ends"
                  type="datetime-local"
                  value={editEndsAt}
                  onChange={(e) => setEditEndsAt(e.target.value)}
                />
              </div>
            </div>

            <div className="form-group">
              <label htmlFor="edit-description">Description</label>
              <textarea
                id="edit-description"
                rows={3}
                maxLength={5000}
                value={editDescription}
                onChange={(e) => setEditDescription(e.target.value)}
              />
            </div>

            <div className="form-group">
              <label className="checkbox-inline" htmlFor="edit-active">
                <input
                  id="edit-active"
                  type="checkbox"
                  checked={editActive}
                  onChange={(e) => setEditActive(e.target.checked)}
                />
                <span>Accepting bookings (active)</span>
              </label>
            </div>

            <button type="submit" className="btn btn-primary" disabled={editSubmitting}>
              {editSubmitting ? 'Saving changes…' : 'Save Changes'}
            </button>
          </form>
        </section>
      )}
    </div>
  );
}
