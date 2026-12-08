const memoryStore = new Map<string, string>();

function generateUuid(): string {
  if (typeof crypto !== 'undefined' && typeof crypto.randomUUID === 'function') {
    return crypto.randomUUID();
  }
  return 'xxxxxxxx-xxxx-4xxx-yxxx-xxxxxxxxxxxx'.replace(/[xy]/g, (char) => {
    const rand = Math.floor(Math.random() * 16);
    const value = char === 'x' ? rand : (rand & 0x3) | 0x8;
    return value.toString(16);
  });
}

function readStore(key: string): string | null {
  try {
    return window.sessionStorage.getItem(key);
  } catch {
    return memoryStore.get(key) ?? null;
  }
}

function writeStore(key: string, value: string): void {
  memoryStore.set(key, value);
  try {
    window.sessionStorage.setItem(key, value);
  } catch {
    // Fallback to in-memory store when storage is unavailable.
  }
}

function removeStore(key: string): void {
  memoryStore.delete(key);
  try {
    window.sessionStorage.removeItem(key);
  } catch {
    // Ignore storage failures.
  }
}

export function holdScopeKey(userId: number, eventId: number, seats: number): string {
  return `idem:hold:${userId}:${eventId}:${seats}`;
}

export function confirmScopeKey(userId: number, reservationId: number): string {
  return `idem:confirm:${userId}:${reservationId}`;
}

/**
 * Retrieve the existing idempotency key for a logical operation, or generate
 * and persist one if none exists yet. Retrying the same logical operation
 * reuses the same key rather than creating a new one on each attempt.
 */
export function getOrCreateIdempotencyKey(scopeKey: string): string {
  const existing = readStore(scopeKey);
  if (existing) return existing;
  const created = generateUuid();
  writeStore(scopeKey, created);
  return created;
}

export function rotateIdempotencyKey(scopeKey: string): string {
  const created = generateUuid();
  writeStore(scopeKey, created);
  return created;
}

export function clearIdempotencyKey(scopeKey: string): void {
  removeStore(scopeKey);
}
