import { apiRequest } from './client';
import type {
  Booking,
  BookingListResponse,
  Reservation,
  ReservationListResponse,
} from '../types/api';

export function createHold(
  eventId: number,
  seats: number,
  token: string,
  idempotencyKey: string,
): Promise<Reservation> {
  return apiRequest<Reservation>(`/api/v1/events/${eventId}/reservations`, {
    method: 'POST',
    body: { seats },
    token,
    idempotencyKey,
  });
}

export function cancelHold(
  eventId: number,
  reservationId: number,
  token: string,
): Promise<Reservation> {
  return apiRequest<Reservation>(
    `/api/v1/events/${eventId}/reservations/${reservationId}`,
    {
      method: 'DELETE',
      token,
    },
  );
}

export function confirmHold(
  reservationId: number,
  token: string,
  idempotencyKey: string,
): Promise<Booking> {
  return apiRequest<Booking>(`/api/v1/reservations/${reservationId}/confirm`, {
    method: 'POST',
    token,
    idempotencyKey,
  });
}

export function listMyReservations(token: string): Promise<ReservationListResponse> {
  return apiRequest<ReservationListResponse>('/api/v1/me/reservations', { token });
}

export function listMyBookings(token: string): Promise<BookingListResponse> {
  return apiRequest<BookingListResponse>('/api/v1/me/bookings', { token });
}

export function cancelBooking(bookingId: number, token: string): Promise<Booking> {
  return apiRequest<Booking>(`/api/v1/bookings/${bookingId}`, {
    method: 'DELETE',
    token,
  });
}
