import { apiRequest } from './client';
import type { EventAvailability, EventItem, EventListResponse } from '../types/api';

export interface EventCreatePayload {
  title: string;
  description?: string | null;
  venue?: string | null;
  starts_at?: string | null;
  ends_at?: string | null;
  capacity: number;
  is_active: boolean;
}

export type EventUpdatePayload = Partial<EventCreatePayload>;

export function listEvents(activeOnly = true): Promise<EventListResponse> {
  const params = new URLSearchParams({ active_only: String(activeOnly) });
  return apiRequest<EventListResponse>(`/api/v1/events?${params.toString()}`);
}

export function getEvent(eventId: number): Promise<EventItem> {
  return apiRequest<EventItem>(`/api/v1/events/${eventId}`);
}

export function getEventAvailability(eventId: number, token: string): Promise<EventAvailability> {
  return apiRequest<EventAvailability>(`/api/v1/events/${eventId}/availability`, {
    token,
  });
}

export function createEvent(payload: EventCreatePayload, token: string): Promise<EventItem> {
  return apiRequest<EventItem>('/api/v1/events', {
    method: 'POST',
    body: payload,
    token,
  });
}

export function updateEvent(
  eventId: number,
  payload: EventUpdatePayload,
  token: string,
): Promise<EventItem> {
  return apiRequest<EventItem>(`/api/v1/events/${eventId}`, {
    method: 'PATCH',
    body: payload,
    token,
  });
}
