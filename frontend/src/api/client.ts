import type { ApiErrorDetail, ApiErrorPayload } from '../types/api';

const DEFAULT_API_BASE_URL = 'http://127.0.0.1:8000';

export function getApiBaseUrl(): string {
  const raw = import.meta.env.VITE_API_BASE_URL;
  if (typeof raw === 'string') {
    return raw.trim().replace(/\/+$/, '');
  }
  return DEFAULT_API_BASE_URL;
}

export class ApiError extends Error {
  status: number;
  code: string;
  details?: ApiErrorDetail[];
  isNetworkError: boolean;

  constructor(
    message: string,
    options: {
      status?: number;
      code?: string;
      details?: ApiErrorDetail[];
      isNetworkError?: boolean;
    } = {},
  ) {
    super(message);
    this.name = 'ApiError';
    this.status = options.status ?? 0;
    this.code = options.code ?? 'api_error';
    this.details = options.details;
    this.isNetworkError = options.isNetworkError ?? false;
  }
}

type UnauthorizedHandler = () => void;

let unauthorizedHandler: UnauthorizedHandler | null = null;

export function setUnauthorizedHandler(handler: UnauthorizedHandler | null): void {
  unauthorizedHandler = handler;
}

export interface RequestOptions {
  method?: 'GET' | 'POST' | 'PATCH' | 'DELETE';
  body?: unknown;
  token?: string | null;
  idempotencyKey?: string;
  skipUnauthorizedRedirect?: boolean;
}

export async function apiRequest<T>(path: string, options: RequestOptions = {}): Promise<T> {
  const { method = 'GET', body, token, idempotencyKey, skipUnauthorizedRedirect = false } = options;
  const headers: Record<string, string> = {};

  if (body !== undefined) {
    headers['Content-Type'] = 'application/json';
  }
  if (token) {
    headers.Authorization = `Bearer ${token}`;
  }
  if (idempotencyKey) {
    headers['X-Idempotency-Key'] = idempotencyKey;
  }

  let response: Response;
  try {
    response = await fetch(`${getApiBaseUrl()}${path}`, {
      method,
      headers,
      body: body !== undefined ? JSON.stringify(body) : undefined,
    });
  } catch {
    throw new ApiError(
      'Unable to reach the server. Check your connection and retry.',
      { status: 0, code: 'network_error', isNetworkError: true },
    );
  }

  let parsed: unknown = null;
  const contentType = response.headers.get('content-type') ?? '';
  if (contentType.includes('application/json')) {
    try {
      parsed = await response.json();
    } catch {
      parsed = null;
    }
  }

  if (!response.ok) {
    const payload = (parsed ?? {}) as ApiErrorPayload;
    const errObj = payload.error;
    const message =
      errObj?.message ||
      (response.status === 401
        ? 'Your session has expired. Please sign in again.'
        : `Request failed with status ${response.status}.`);

    if (response.status === 401 && token && !skipUnauthorizedRedirect && unauthorizedHandler) {
      unauthorizedHandler();
    }

    throw new ApiError(message, {
      status: response.status,
      code: errObj?.code ?? 'http_error',
      details: errObj?.details,
    });
  }

  return parsed as T;
}

export function formatApiError(err: unknown): string {
  if (err instanceof ApiError) {
    if (err.details && err.details.length > 0) {
      const detailSummary = err.details
        .map((d) => (d.field ? `${d.field}: ${d.message}` : d.message))
        .join('; ');
      return `${err.message} (${detailSummary})`;
    }
    return err.message;
  }
  if (err instanceof Error) {
    return err.message;
  }
  return 'An unexpected error occurred.';
}
