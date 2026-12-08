import { apiRequest } from './client';
import type { TokenResponse, User } from '../types/api';

export interface RegisterPayload {
  email: string;
  password: string;
  full_name: string;
}

export interface LoginPayload {
  email: string;
  password: string;
}

export function registerUser(payload: RegisterPayload): Promise<User> {
  return apiRequest<User>('/api/v1/auth/register', {
    method: 'POST',
    body: payload,
    skipUnauthorizedRedirect: true,
  });
}

export function loginUser(payload: LoginPayload): Promise<TokenResponse> {
  return apiRequest<TokenResponse>('/api/v1/auth/login', {
    method: 'POST',
    body: payload,
    skipUnauthorizedRedirect: true,
  });
}

export function fetchCurrentUser(token: string): Promise<User> {
  return apiRequest<User>('/api/v1/auth/me', {
    method: 'GET',
    token,
  });
}
