export type UserRole = 'customer' | 'organizer';

export interface User {
  id: number;
  email: string;
  full_name: string;
  role: UserRole;
  is_active: boolean;
}

export interface TokenResponse {
  access_token: string;
  token_type: string;
  expires_in: number;
  user: User;
}

export interface EventItem {
  id: number;
  organizer_id: number;
  title: string;
  description: string | null;
  venue: string | null;
  starts_at: string | null;
  ends_at: string | null;
  capacity: number;
  is_active: boolean;
  created_at: string;
  updated_at: string;
}

export interface EventListResponse {
  items: EventItem[];
  total: number;
}

export interface EventAvailability {
  event_id: number;
  capacity: number;
  reserved_seats: number;
  booked_seats: number;
  available_seats: number;
  is_sold_out: boolean;
}

export type ReservationStatus = 'pending' | 'confirmed' | 'cancelled' | 'expired';

export interface Reservation {
  id: number;
  event_id: number;
  seats: number;
  status: ReservationStatus;
  expires_at: string;
  created_at: string;
}

export interface ReservationListResponse {
  items: Reservation[];
  total: number;
}

export type BookingStatus = 'confirmed' | 'cancelled';

export interface Booking {
  id: number;
  reservation_id: number;
  event_id: number;
  seats: number;
  status: BookingStatus;
  booked_at: string;
  created_at: string;
}

export interface BookingListResponse {
  items: Booking[];
  total: number;
}

export interface ApiErrorDetail {
  field: string;
  message: string;
}

export interface ApiErrorPayload {
  error?: {
    code?: string;
    message?: string;
    details?: ApiErrorDetail[];
  };
}
