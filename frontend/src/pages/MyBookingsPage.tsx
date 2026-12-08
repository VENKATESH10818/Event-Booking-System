import { useCallback, useEffect, useMemo, useState } from 'react';
import { Link } from 'react-router-dom';
import {
  cancelBooking,
  cancelHold,
  confirmHold,
  listMyBookings,
  listMyReservations,
} from '../api/bookings';
import { ApiError, formatApiError } from '../api/client';
import { listEvents } from '../api/events';
import { AlertBanner } from '../components/AlertBanner';
import { ConfirmDialog } from '../components/ConfirmDialog';
import { HoldCountdown } from '../components/HoldCountdown';
import { StatusBadge } from '../components/StatusBadge';
import { useAuth } from '../context/AuthContext';
import type { Booking, EventItem, Reservation } from '../types/api';
import { formatDateTime } from '../utils/format';
import {
  clearIdempotencyKey,
  confirmScopeKey,
  getOrCreateIdempotencyKey,
} from '../utils/idempotency';

export function MyBookingsPage() {
  const { user, token } = useAuth();
  const [bookings, setBookings] = useState<Booking[]>([]);
  const [reservations, setReservations] = useState<Reservation[]>([]);
  const [eventMap, setEventMap] = useState<Record<number, EventItem>>({});
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [bannerSuccess, setBannerSuccess] = useState<string | null>(null);
  const [busyReservationId, setBusyReservationId] = useState<number | null>(null);
  const [expiredHoldIds, setExpiredHoldIds] = useState<Record<number, boolean>>({});
  const [bookingToCancel, setBookingToCancel] = useState<Booking | null>(null);
  const [cancelBusy, setCancelBusy] = useState(false);

  const loadData = useCallback(async () => {
    if (!token) return;
    setLoading(true);
    setError(null);
    try {
      const [bookingsRes, reservationsRes, eventsRes] = await Promise.all([
        listMyBookings(token),
        listMyReservations(token),
        listEvents(false),
      ]);
      setBookings(bookingsRes.items);
      setReservations(reservationsRes.items);
      const map: Record<number, EventItem> = {};
      for (const ev of eventsRes.items) {
        map[ev.id] = ev;
      }
      setEventMap(map);
      setExpiredHoldIds({});
    } catch (err) {
      setError(formatApiError(err));
    } finally {
      setLoading(false);
    }
  }, [token]);

  useEffect(() => {
    void loadData();
  }, [loadData]);

  const activeHolds = useMemo(
    () =>
      reservations.filter(
        (r) =>
          r.status === 'pending' &&
          !expiredHoldIds[r.id] &&
          Date.parse(r.expires_at) > Date.now(),
      ),
    [reservations, expiredHoldIds],
  );

  const pastHolds = useMemo(
    () =>
      reservations.filter(
        (r) =>
          r.status !== 'pending' ||
          Boolean(expiredHoldIds[r.id]) ||
          Date.parse(r.expires_at) <= Date.now(),
      ),
    [reservations, expiredHoldIds],
  );

  const handleConfirmHold = async (hold: Reservation) => {
    if (!user || !token) return;
    const scope = confirmScopeKey(user.id, hold.id);
    const idempotencyKey = getOrCreateIdempotencyKey(scope);

    setBusyReservationId(hold.id);
    setError(null);
    setBannerSuccess(null);

    try {
      const booking = await confirmHold(hold.id, token, idempotencyKey);
      clearIdempotencyKey(scope);
      setBannerSuccess(`Booking #${booking.id} confirmed for ${booking.seats} seat(s).`);
      await loadData();
    } catch (err) {
      setError(formatApiError(err));
      if (err instanceof ApiError && err.status === 409) {
        if (err.message.toLowerCase().includes('expired')) {
          setExpiredHoldIds((prev) => ({ ...prev, [hold.id]: true }));
          clearIdempotencyKey(scope);
        }
        await loadData();
      }
    } finally {
      setBusyReservationId(null);
    }
  };

  const handleCancelHold = async (hold: Reservation) => {
    if (!user || !token) return;
    setBusyReservationId(hold.id);
    setError(null);
    setBannerSuccess(null);

    try {
      await cancelHold(hold.event_id, hold.id, token);
      clearIdempotencyKey(confirmScopeKey(user.id, hold.id));
      setBannerSuccess(`Hold #${hold.id} cancelled and seats released.`);
      await loadData();
    } catch (err) {
      setError(formatApiError(err));
      await loadData();
    } finally {
      setBusyReservationId(null);
    }
  };

  const handleConfirmCancelBooking = async () => {
    if (!token || !bookingToCancel) return;
    setCancelBusy(true);
    setError(null);
    setBannerSuccess(null);

    try {
      const updated = await cancelBooking(bookingToCancel.id, token);
      setBannerSuccess(`Booking #${updated.id} cancelled and seats released.`);
      setBookingToCancel(null);
      await loadData();
    } catch (err) {
      setError(formatApiError(err));
      setBookingToCancel(null);
    } finally {
      setCancelBusy(false);
    }
  };

  if (loading) {
    return (
      <div className="state-card" role="status">
        <div className="spinner" aria-hidden="true" />
        <p>Loading your bookings and active holds…</p>
      </div>
    );
  }

  return (
    <div className="details-stack">
      <div className="page-header">
        <div>
          <h1>My Bookings & Holds</h1>
          <p className="muted">Confirm active seat holds before expiration or manage confirmed bookings.</p>
        </div>
        <button type="button" className="btn btn-secondary" onClick={() => void loadData()}>
          Refresh
        </button>
      </div>

      {error && (
        <AlertBanner variant="error" onDismiss={() => setError(null)}>
          {error}
        </AlertBanner>
      )}
      {bannerSuccess && (
        <AlertBanner variant="success" onDismiss={() => setBannerSuccess(null)}>
          {bannerSuccess}
        </AlertBanner>
      )}

      {/* Active Holds */}
      <section className="card" aria-labelledby="active-holds-heading">
        <h2 id="active-holds-heading">Active Seat Holds ({activeHolds.length})</h2>
        {activeHolds.length === 0 ? (
          <p className="muted">
            You have no active temporary holds. <Link to="/">Browse events</Link> to reserve seats.
          </p>
        ) : (
          <div className="list-stack">
            {activeHolds.map((hold) => {
              const ev = eventMap[hold.event_id];
              const isBusy = busyReservationId === hold.id;
              return (
                <article key={hold.id} className="item-row">
                  <div className="item-main">
                    <div className="item-title-row">
                      <Link to={`/events/${hold.event_id}`} className="item-title">
                        {ev ? ev.title : `Event #${hold.event_id}`}
                      </Link>
                      <StatusBadge status={hold.status} />
                    </div>
                    <p className="muted">
                      Hold #{hold.id} · {hold.seats} seat(s) ·{' '}
                      {ev?.venue ? `${ev.venue} · ` : ''}
                      Time left:{' '}
                      <HoldCountdown
                        expiresAt={hold.expires_at}
                        onExpire={() => {
                          if (user) {
                            clearIdempotencyKey(confirmScopeKey(user.id, hold.id));
                          }
                          setExpiredHoldIds((prev) => ({ ...prev, [hold.id]: true }));
                        }}
                      />
                    </p>
                  </div>
                  <div className="actions-row">
                    <button
                      type="button"
                      className="btn btn-primary btn-sm"
                      disabled={isBusy}
                      onClick={() => void handleConfirmHold(hold)}
                    >
                      {isBusy ? 'Working…' : 'Confirm Booking'}
                    </button>
                    <button
                      type="button"
                      className="btn btn-secondary btn-sm"
                      disabled={isBusy}
                      onClick={() => void handleCancelHold(hold)}
                    >
                      Release Hold
                    </button>
                  </div>
                </article>
              );
            })}
          </div>
        )}
      </section>

      {/* Bookings */}
      <section className="card" aria-labelledby="bookings-list-heading">
        <h2 id="bookings-list-heading">Confirmed & Past Bookings ({bookings.length})</h2>
        {bookings.length === 0 ? (
          <div className="empty-inline">
            <p className="muted">You do not have any bookings yet.</p>
            <Link to="/" className="btn btn-primary btn-sm">
              Explore Events
            </Link>
          </div>
        ) : (
          <div className="list-stack">
            {bookings.map((booking) => {
              const ev = eventMap[booking.event_id];
              return (
                <article key={booking.id} className="item-row">
                  <div className="item-main">
                    <div className="item-title-row">
                      <Link to={`/events/${booking.event_id}`} className="item-title">
                        {ev ? ev.title : `Event #${booking.event_id}`}
                      </Link>
                      <StatusBadge status={booking.status} />
                    </div>
                    <p className="muted">
                      Booking #{booking.id} · {booking.seats} seat(s) · Booked{' '}
                      {formatDateTime(booking.booked_at)}
                    </p>
                  </div>
                  {booking.status === 'confirmed' && (
                    <div className="actions-row">
                      <button
                        type="button"
                        className="btn btn-danger btn-sm"
                        onClick={() => setBookingToCancel(booking)}
                      >
                        Cancel Booking
                      </button>
                    </div>
                  )}
                </article>
              );
            })}
          </div>
        )}
      </section>

      {/* Past Hold History */}
      {pastHolds.length > 0 && (
        <section className="card" aria-labelledby="past-holds-heading">
          <h2 id="past-holds-heading">Reservation History ({pastHolds.length})</h2>
          <div className="list-stack">
            {pastHolds.map((hold) => {
              const ev = eventMap[hold.event_id];
              const displayStatus =
                hold.status === 'pending' &&
                (expiredHoldIds[hold.id] || Date.parse(hold.expires_at) <= Date.now())
                  ? 'expired'
                  : hold.status;
              return (
                <article key={hold.id} className="item-row item-row-muted">
                  <div className="item-main">
                    <div className="item-title-row">
                      <Link to={`/events/${hold.event_id}`} className="item-title">
                        {ev ? ev.title : `Event #${hold.event_id}`}
                      </Link>
                      <StatusBadge status={displayStatus} />
                    </div>
                    <p className="muted">
                      Hold #{hold.id} · {hold.seats} seat(s) · Created{' '}
                      {formatDateTime(hold.created_at)}
                    </p>
                  </div>
                </article>
              );
            })}
          </div>
        </section>
      )}

      <ConfirmDialog
        open={bookingToCancel !== null}
        title="Cancel Confirmed Booking?"
        description={
          bookingToCancel
            ? `Cancelling Booking #${bookingToCancel.id} will immediately release ${bookingToCancel.seats} seat(s) back to the event pool.`
            : ''
        }
        confirmLabel="Yes, Cancel Booking"
        cancelLabel="Keep Booking"
        danger
        isBusy={cancelBusy}
        onConfirm={() => void handleConfirmCancelBooking()}
        onCancel={() => setBookingToCancel(null)}
      />
    </div>
  );
}
