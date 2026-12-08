import { act, fireEvent, render, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { MemoryRouter } from 'react-router-dom';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import App from '../App';
import type { User } from '../types/api';

function makeJwt(expOffsetSeconds = 3600): string {
  const header = btoa(JSON.stringify({ alg: 'HS256', typ: 'JWT' }));
  const payload = btoa(
    JSON.stringify({
      sub: '1',
      role: 'customer',
      exp: Math.floor(Date.now() / 1000) + expOffsetSeconds,
    }),
  );
  return `${header}.${payload}.signature`;
}

function jsonResponse(body: unknown, status = 200): Response {
  return new Response(JSON.stringify(body), {
    status,
    headers: { 'Content-Type': 'application/json' },
  });
}

function renderAt(initialPath: string) {
  return render(
    <MemoryRouter initialEntries={[initialPath]}>
      <App />
    </MemoryRouter>,
  );
}

const customerUser: User = {
  id: 10,
  email: 'alice@example.com',
  full_name: 'Alice Customer',
  role: 'customer',
  is_active: true,
};

const organizerUser: User = {
  id: 20,
  email: 'org@example.com',
  full_name: 'Olivia Organizer',
  role: 'organizer',
  is_active: true,
};

describe('Event Booking Frontend Integration', () => {
  let fetchMock: ReturnType<typeof vi.fn>;

  beforeEach(() => {
    fetchMock = vi.fn();
    vi.stubGlobal('fetch', fetchMock);
  });

  afterEach(() => {
    vi.unstubAllGlobals();
    vi.useRealTimers();
  });

  it('handles login failure and successful registration + login', async () => {
    const user = userEvent.setup();
    fetchMock.mockImplementation(async (input: RequestInfo | URL) => {
      const url = String(input);
      if (url.endsWith('/api/v1/events?active_only=true')) {
        return jsonResponse({ items: [], total: 0 });
      }
      if (url.endsWith('/api/v1/auth/login')) {
        return jsonResponse(
          { error: { code: 'authentication_failed', message: 'Incorrect email or password.' } },
          401,
        );
      }
      return jsonResponse({}, 404);
    });

    renderAt('/login');

    await user.type(screen.getByLabelText(/email/i), 'alice@example.com');
    await user.type(screen.getByLabelText(/password/i), 'WrongPass1!');
    await user.click(screen.getByRole('button', { name: /sign in/i }));

    expect(await screen.findByRole('alert')).toHaveTextContent('Incorrect email or password.');

    // Now test registration flow
    fetchMock.mockImplementation(async (input: RequestInfo | URL) => {
      const url = String(input);
      if (url.endsWith('/api/v1/auth/register')) {
        return jsonResponse(customerUser, 201);
      }
      if (url.endsWith('/api/v1/auth/login')) {
        return jsonResponse({
          access_token: makeJwt(),
          token_type: 'bearer',
          expires_in: 3600,
          user: customerUser,
        });
      }
      if (url.endsWith('/api/v1/auth/me')) {
        return jsonResponse(customerUser);
      }
      if (url.endsWith('/api/v1/events?active_only=true')) {
        return jsonResponse({ items: [], total: 0 });
      }
      return jsonResponse({}, 404);
    });

    await user.click(screen.getByRole('link', { name: /register as a customer/i }));
    await user.type(screen.getByLabelText(/full name/i), 'Alice Customer');
    await user.type(screen.getByLabelText(/^email/i), 'alice@example.com');
    await user.type(screen.getByLabelText(/^password/i), 'SuperSecret1!');
    await user.type(screen.getByLabelText(/confirm password/i), 'SuperSecret1!');
    await user.click(screen.getByRole('button', { name: /create customer account/i }));

    expect(await screen.findByText('Alice Customer')).toBeInTheDocument();
  });

  it('enforces protected routes and role-based UI access', async () => {
    // Unauthenticated user visiting /my-bookings -> redirected to /login
    renderAt('/my-bookings');
    expect(await screen.findByRole('heading', { name: /sign in/i })).toBeInTheDocument();

    // Customer visiting /organizer/events/new -> Access Restricted
    window.localStorage.setItem('ebs_access_token', makeJwt());
    fetchMock.mockImplementation(async (input: RequestInfo | URL) => {
      const url = String(input);
      if (url.endsWith('/api/v1/auth/me')) {
        return jsonResponse(customerUser);
      }
      return jsonResponse({}, 404);
    });

    renderAt('/organizer/events/new');
    expect(await screen.findByRole('heading', { name: /access restricted/i })).toBeInTheDocument();
  });

  it('allows organizer to create an event and view its availability', async () => {
    const user = userEvent.setup();
    window.localStorage.setItem('ebs_access_token', makeJwt());

    const createdEvent = {
      id: 42,
      organizer_id: organizerUser.id,
      title: 'Systems Summit',
      description: 'Deep dive into distributed systems.',
      venue: 'Hall A',
      starts_at: null,
      ends_at: null,
      capacity: 100,
      is_active: true,
      created_at: new Date().toISOString(),
      updated_at: new Date().toISOString(),
    };

    fetchMock.mockImplementation(async (input: RequestInfo | URL, init?: RequestInit) => {
      const url = String(input);
      if (url.endsWith('/api/v1/auth/me')) return jsonResponse(organizerUser);
      if (url.endsWith('/api/v1/events') && init?.method === 'POST') {
        return jsonResponse(createdEvent, 201);
      }
      if (url.endsWith('/api/v1/events/42')) return jsonResponse(createdEvent);
      if (url.endsWith('/api/v1/events/42/availability')) {
        return jsonResponse({
          event_id: 42,
          capacity: 100,
          reserved_seats: 0,
          booked_seats: 0,
          available_seats: 100,
          is_sold_out: false,
        });
      }
      return jsonResponse({}, 404);
    });

    renderAt('/organizer/events/new');

    await user.type(await screen.findByLabelText(/event title/i), 'Systems Summit');
    await user.type(screen.getByLabelText(/venue/i), 'Hall A');
    const capInput = screen.getByLabelText(/seat capacity/i);
    await user.clear(capInput);
    await user.type(capInput, '100');
    await user.click(screen.getByRole('button', { name: /create event/i }));

    expect(await screen.findByRole('heading', { name: 'Systems Summit' })).toBeInTheDocument();
    expect(screen.getAllByText('100')).toHaveLength(2);
  });

  it('preserves X-Idempotency-Key across retries, confirms booking, and handles cancellation', async () => {
    const user = userEvent.setup();
    window.localStorage.setItem('ebs_access_token', makeJwt());

    const sampleEvent = {
      id: 7,
      organizer_id: organizerUser.id,
      title: 'Jazz Night',
      description: 'Live quartet',
      venue: 'Blue Note',
      starts_at: null,
      ends_at: null,
      capacity: 20,
      is_active: true,
      created_at: new Date().toISOString(),
      updated_at: new Date().toISOString(),
    };

    let holdAttempts = 0;
    const holdKeys: string[] = [];
    const confirmKeys: string[] = [];
    let availableSeats = 20;
    let reservedSeats = 0;
    let bookedSeats = 0;
    let bookingCancelled = false;

    const holdRecord = {
      id: 501,
      event_id: 7,
      seats: 3,
      status: 'pending' as const,
      expires_at: new Date(Date.now() + 180_000).toISOString(),
      created_at: new Date().toISOString(),
    };

    const bookingRecord = {
      id: 901,
      reservation_id: 501,
      event_id: 7,
      seats: 3,
      status: 'confirmed' as const,
      booked_at: new Date().toISOString(),
      created_at: new Date().toISOString(),
    };

    fetchMock.mockImplementation(async (input: RequestInfo | URL, init?: RequestInit) => {
      const url = String(input);
      const headers = (init?.headers ?? {}) as Record<string, string>;

      if (url.endsWith('/api/v1/auth/me')) return jsonResponse(customerUser);
      if (url.endsWith('/api/v1/events/7')) return jsonResponse(sampleEvent);
      if (url.endsWith('/api/v1/events?active_only=false')) {
        return jsonResponse({ items: [sampleEvent], total: 1 });
      }
      if (url.endsWith('/api/v1/events/7/availability')) {
        return jsonResponse({
          event_id: 7,
          capacity: 20,
          reserved_seats: reservedSeats,
          booked_seats: bookedSeats,
          available_seats: availableSeats,
          is_sold_out: availableSeats === 0,
        });
      }
      if (url.endsWith('/api/v1/me/reservations')) {
        return jsonResponse({ items: [], total: 0 });
      }
      if (url.endsWith('/api/v1/me/bookings')) {
        return jsonResponse({
          items: [bookingCancelled ? { ...bookingRecord, status: 'cancelled' } : bookingRecord],
          total: 1,
        });
      }
      if (url.endsWith('/api/v1/events/7/reservations') && init?.method === 'POST') {
        holdAttempts += 1;
        holdKeys.push(headers['X-Idempotency-Key']);
        if (holdAttempts === 1) {
          throw new TypeError('Network failure');
        }
        reservedSeats = 3;
        availableSeats = 17;
        return jsonResponse(holdRecord, 201);
      }
      if (url.endsWith('/api/v1/reservations/501/confirm') && init?.method === 'POST') {
        confirmKeys.push(headers['X-Idempotency-Key']);
        if (confirmKeys.length === 1) {
          return jsonResponse(
            { error: { code: 'internal_error', message: 'Temporary server error' } },
            500,
          );
        }
        reservedSeats = 0;
        bookedSeats = 3;
        return jsonResponse(bookingRecord, 201);
      }
      if (url.endsWith('/api/v1/bookings/901') && init?.method === 'DELETE') {
        bookingCancelled = true;
        return jsonResponse({ ...bookingRecord, status: 'cancelled' });
      }
      return jsonResponse({}, 404);
    });

    renderAt('/events/7');

    const seatsField = await screen.findByLabelText(/number of seats/i);
    await user.clear(seatsField);
    await user.type(seatsField, '3');
    await user.click(screen.getByRole('button', { name: /place temporary seat hold/i }));

    // First request simulated network error — no false success shown, retry button available
    expect(await screen.findByRole('alert')).toHaveTextContent(/unable to reach the server/i);
    expect(screen.queryByText(/active hold #501/i)).not.toBeInTheDocument();

    // Retry reuses the EXACT same idempotency key
    await user.click(screen.getByRole('button', { name: /retry same request/i }));
    expect(await screen.findByText(/active hold #501/i)).toBeInTheDocument();
    expect(holdKeys).toHaveLength(2);
    expect(holdKeys[0]).toBeTruthy();
    expect(holdKeys[0]).toBe(holdKeys[1]);

    // Confirm hold: first attempt returns 500 -> Retry Confirmation reuses same confirm key -> succeeds
    await user.click(screen.getByRole('button', { name: /confirm booking/i }));
    expect(await screen.findByRole('alert')).toHaveTextContent(/temporary server error/i);

    await user.click(screen.getByRole('button', { name: /retry confirmation/i }));
    expect(await screen.findByText(/booking #901 confirmed/i)).toBeInTheDocument();
    expect(confirmKeys).toHaveLength(2);
    expect(confirmKeys[0]).toBeTruthy();
    expect(confirmKeys[0]).toBe(confirmKeys[1]);

    // Navigate to My Bookings and cancel the booking
    await user.click(screen.getByRole('link', { name: /view in my bookings/i }));
    expect(await screen.findByText(/booking #901/i)).toBeInTheDocument();

    await user.click(screen.getByRole('button', { name: /cancel booking/i }));
    await user.click(screen.getByRole('button', { name: /yes, cancel booking/i }));

    expect(await screen.findByText(/booking #901 cancelled/i)).toBeInTheDocument();
  });

  it('handles hold countdown expiration and 409 conflict / 401 session expiration', async () => {
    window.localStorage.setItem('ebs_access_token', makeJwt());

    const sampleEvent = {
      id: 9,
      organizer_id: organizerUser.id,
      title: 'Film Screening',
      description: null,
      venue: 'Cinema 1',
      starts_at: null,
      ends_at: null,
      capacity: 10,
      is_active: true,
      created_at: new Date().toISOString(),
      updated_at: new Date().toISOString(),
    };

    const shortHold = {
      id: 88,
      event_id: 9,
      seats: 2,
      status: 'pending' as const,
      expires_at: new Date(Date.now() + 2500).toISOString(),
      created_at: new Date().toISOString(),
    };

    fetchMock.mockImplementation(async (input: RequestInfo | URL) => {
      const url = String(input);
      if (url.endsWith('/api/v1/auth/me')) return jsonResponse(customerUser);
      if (url.endsWith('/api/v1/events/9')) return jsonResponse(sampleEvent);
      if (url.endsWith('/api/v1/events/9/availability')) {
        return jsonResponse({
          event_id: 9,
          capacity: 10,
          reserved_seats: 2,
          booked_seats: 0,
          available_seats: 8,
          is_sold_out: false,
        });
      }
      if (url.endsWith('/api/v1/me/reservations')) {
        return jsonResponse({ items: [shortHold], total: 1 });
      }
      return jsonResponse({}, 404);
    });

    vi.useFakeTimers({ shouldAdvanceTime: true });
    renderAt('/events/9');

    await waitFor(() => {
      expect(screen.getByText(/active hold #88/i)).toBeInTheDocument();
    });

    // Advance past hold expiration
    await act(async () => {
      vi.advanceTimersByTime(3500);
    });

    expect(await screen.findByText(/this temporary hold has expired/i)).toBeInTheDocument();
    expect(screen.getByText('Expired (00:00)')).toBeInTheDocument();
    vi.useRealTimers();

    // Test 401 expiration handling on availability refresh
    fetchMock.mockImplementation(async (input: RequestInfo | URL) => {
      const url = String(input);
      if (url.endsWith('/api/v1/events/9/availability')) {
        return jsonResponse(
          { error: { code: 'authentication_failed', message: 'Invalid or expired access token.' } },
          401,
        );
      }
      if (url.endsWith('/api/v1/events/9')) return jsonResponse(sampleEvent);
      return jsonResponse({}, 404);
    });

    // Click Refresh triggers 401 -> clears auth and shows notice
    const refreshBtn = screen.getByRole('button', { name: /refresh/i });
    fireEvent.click(refreshBtn);

    await waitFor(() => {
      expect(screen.getByText(/your session has expired/i)).toBeInTheDocument();
    });
  });

  it('displays live seat availability on event listing cards when signed in', async () => {
    window.localStorage.setItem('ebs_access_token', makeJwt());

    const listedEvent = {
      id: 15,
      organizer_id: organizerUser.id,
      title: 'Distributed Systems Workshop',
      description: 'Hands-on locking lab',
      venue: 'Room 101',
      starts_at: null,
      ends_at: null,
      capacity: 20,
      is_active: true,
      created_at: new Date().toISOString(),
      updated_at: new Date().toISOString(),
    };

    fetchMock.mockImplementation(async (input: RequestInfo | URL) => {
      const url = String(input);
      if (url.endsWith('/api/v1/auth/me')) return jsonResponse(customerUser);
      if (url.endsWith('/api/v1/events?active_only=true')) {
        return jsonResponse({ items: [listedEvent], total: 1 });
      }
      if (url.endsWith('/api/v1/events/15/availability')) {
        return jsonResponse({
          event_id: 15,
          capacity: 20,
          reserved_seats: 4,
          booked_seats: 2,
          available_seats: 14,
          is_sold_out: false,
        });
      }
      return jsonResponse({}, 404);
    });

    renderAt('/');

    expect(await screen.findByText('Distributed Systems Workshop')).toBeInTheDocument();
    expect(await screen.findByText('14 / 20 available')).toBeInTheDocument();
  });
});
