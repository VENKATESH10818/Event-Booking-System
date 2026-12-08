import { useCallback, useEffect, useMemo, useState } from 'react';
import { Link } from 'react-router-dom';
import { formatApiError } from '../api/client';
import { listEvents } from '../api/events';
import { AlertBanner } from '../components/AlertBanner';
import { StatusBadge } from '../components/StatusBadge';
import { useAuth } from '../context/AuthContext';
import type { EventItem } from '../types/api';
import { formatDateTime } from '../utils/format';

export function EventsPage() {
  const { user } = useAuth();
  const [events, setEvents] = useState<EventItem[]>([]);
  const [includeInactive, setIncludeInactive] = useState(false);
  const [query, setQuery] = useState('');
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);

  const loadEvents = useCallback(async () => {
    setLoading(true);
    setError(null);
    try {
      const data = await listEvents(!includeInactive);
      setEvents(data.items);
    } catch (err) {
      setError(formatApiError(err));
    } finally {
      setLoading(false);
    }
  }, [includeInactive]);

  useEffect(() => {
    void loadEvents();
  }, [loadEvents]);

  const filteredEvents = useMemo(() => {
    const q = query.trim().toLowerCase();
    if (!q) return events;
    return events.filter(
      (ev) =>
        ev.title.toLowerCase().includes(q) ||
        (ev.venue && ev.venue.toLowerCase().includes(q)) ||
        (ev.description && ev.description.toLowerCase().includes(q)),
    );
  }, [events, query]);

  return (
    <section aria-labelledby="events-heading">
      <div className="page-header">
        <div>
          <h1 id="events-heading">Upcoming Events</h1>
          <p className="muted">
            Browse limited-capacity events and reserve seats with real-time PostgreSQL locking.
          </p>
        </div>

        {user?.role === 'organizer' && (
          <Link to="/organizer/events/new" className="btn btn-primary">
            + Create Event
          </Link>
        )}
      </div>

      <div className="toolbar-card">
        <search className="search-form">
          <div className="search-field">
            <label htmlFor="event-search" className="visually-hidden">
              Search events by title or venue
            </label>
            <input
              id="event-search"
              type="search"
              placeholder="Search by title, venue, or description…"
              value={query}
              onChange={(e) => setQuery(e.target.value)}
            />
          </div>

          {user?.role === 'organizer' && (
            <label className="checkbox-inline" htmlFor="include-inactive">
              <input
                id="include-inactive"
                type="checkbox"
                checked={includeInactive}
                onChange={(e) => setIncludeInactive(e.target.checked)}
              />
              <span>Include inactive events</span>
            </label>
          )}
        </search>
      </div>

      {error && (
        <AlertBanner
          variant="error"
          action={
            <button type="button" className="btn btn-secondary btn-sm" onClick={() => void loadEvents()}>
              Retry
            </button>
          }
        >
          {error}
        </AlertBanner>
      )}

      {loading ? (
        <div className="state-card" role="status">
          <div className="spinner" aria-hidden="true" />
          <p>Loading events…</p>
        </div>
      ) : filteredEvents.length === 0 ? (
        <div className="state-card">
          <h2>No events found</h2>
          <p className="muted">
            {query.trim()
              ? 'No events match your search filter.'
              : 'There are no active events available right now.'}
          </p>
          {user?.role === 'organizer' && (
            <Link to="/organizer/events/new" className="btn btn-primary">
              Create the first event
            </Link>
          )}
        </div>
      ) : (
        <div className="event-grid">
          {filteredEvents.map((ev) => (
            <article key={ev.id} className="card event-card">
              <div className="event-card-top">
                <StatusBadge status={ev.is_active ? 'active' : 'inactive'} />
                <span className="capacity-chip">{ev.capacity} total seats</span>
              </div>

              <h2 className="event-title">{ev.title}</h2>

              {ev.description && <p className="event-description">{ev.description}</p>}

              <dl className="meta-list">
                <div>
                  <dt>Venue</dt>
                  <dd>{ev.venue || 'Online / TBA'}</dd>
                </div>
                <div>
                  <dt>Starts</dt>
                  <dd>{formatDateTime(ev.starts_at)}</dd>
                </div>
              </dl>

              <div className="event-card-footer">
                <Link to={`/events/${ev.id}`} className="btn btn-primary btn-block">
                  {user?.role === 'organizer' && user.id === ev.organizer_id
                    ? 'View & Manage Event'
                    : 'View Event & Seats'}
                </Link>
              </div>
            </article>
          ))}
        </div>
      )}
    </section>
  );
}
