import {
  createContext,
  useCallback,
  useContext,
  useEffect,
  useMemo,
  useState,
  type ReactNode,
} from 'react';
import { fetchCurrentUser, loginUser, registerUser, type LoginPayload, type RegisterPayload } from '../api/auth';
import { setUnauthorizedHandler } from '../api/client';
import type { User } from '../types/api';

const TOKEN_STORAGE_KEY = 'ebs_access_token';

interface AuthContextValue {
  user: User | null;
  token: string | null;
  isLoading: boolean;
  sessionNotice: string | null;
  clearSessionNotice: () => void;
  login: (payload: LoginPayload) => Promise<User>;
  register: (payload: RegisterPayload) => Promise<User>;
  logout: () => void;
  refreshUser: () => Promise<void>;
}

const AuthContext = createContext<AuthContextValue | null>(null);

function decodeJwtExpiryMs(token: string): number | null {
  try {
    const parts = token.split('.');
    if (parts.length !== 3) return null;
    const base64 = parts[1].replace(/-/g, '+').replace(/_/g, '/');
    const json = JSON.parse(atob(base64)) as { exp?: number };
    return typeof json.exp === 'number' ? json.exp * 1000 : null;
  } catch {
    return null;
  }
}

export function AuthProvider({ children }: { children: ReactNode }) {
  const [token, setToken] = useState<string | null>(() => {
    try {
      const stored = window.localStorage.getItem(TOKEN_STORAGE_KEY);
      if (!stored) return null;
      const expMs = decodeJwtExpiryMs(stored);
      if (expMs !== null && expMs <= Date.now()) {
        window.localStorage.removeItem(TOKEN_STORAGE_KEY);
        return null;
      }
      return stored;
    } catch {
      return null;
    }
  });
  const [user, setUser] = useState<User | null>(null);
  const [isLoading, setIsLoading] = useState<boolean>(() => Boolean(token));
  const [sessionNotice, setSessionNotice] = useState<string | null>(null);

  const clearAuth = useCallback((notice?: string) => {
    try {
      window.localStorage.removeItem(TOKEN_STORAGE_KEY);
    } catch {
      // Ignore storage errors.
    }
    setToken(null);
    setUser(null);
    setIsLoading(false);
    if (notice) {
      setSessionNotice(notice);
    }
  }, []);

  useEffect(() => {
    setUnauthorizedHandler(() => {
      clearAuth('Your session has expired. Please sign in again.');
    });
    return () => setUnauthorizedHandler(null);
  }, [clearAuth]);

  const hydrateUser = useCallback(
    async (activeToken: string) => {
      setIsLoading(true);
      try {
        const me = await fetchCurrentUser(activeToken);
        setUser(me);
      } catch {
        // 401 is handled by unauthorizedHandler; fallback clear for other auth errors
        clearAuth();
      } finally {
        setIsLoading(false);
      }
    },
    [clearAuth],
  );

  useEffect(() => {
    if (!token) {
      setUser(null);
      setIsLoading(false);
      return;
    }
    void hydrateUser(token);
  }, [token, hydrateUser]);

  useEffect(() => {
    if (!token) return;
    const expMs = decodeJwtExpiryMs(token);
    if (expMs === null) return;
    const delayMs = expMs - Date.now();
    if (delayMs <= 0) {
      clearAuth('Your session has expired. Please sign in again.');
      return;
    }
    const timer = window.setTimeout(() => {
      clearAuth('Your session has expired. Please sign in again.');
    }, Math.min(delayMs, 2_147_483_647));
    return () => window.clearTimeout(timer);
  }, [token, clearAuth]);

  const login = useCallback(async (payload: LoginPayload): Promise<User> => {
    const res = await loginUser(payload);
    try {
      window.localStorage.setItem(TOKEN_STORAGE_KEY, res.access_token);
    } catch {
      // Ignore storage errors.
    }
    setSessionNotice(null);
    setToken(res.access_token);
    setUser(res.user);
    setIsLoading(false);
    return res.user;
  }, []);

  const register = useCallback(async (payload: RegisterPayload): Promise<User> => {
    return registerUser(payload);
  }, []);

  const logout = useCallback(() => {
    clearAuth();
    setSessionNotice(null);
  }, [clearAuth]);

  const refreshUser = useCallback(async () => {
    if (token) {
      await hydrateUser(token);
    }
  }, [token, hydrateUser]);

  const clearSessionNotice = useCallback(() => setSessionNotice(null), []);

  const value = useMemo<AuthContextValue>(
    () => ({
      user,
      token,
      isLoading,
      sessionNotice,
      clearSessionNotice,
      login,
      register,
      logout,
      refreshUser,
    }),
    [user, token, isLoading, sessionNotice, clearSessionNotice, login, register, logout, refreshUser],
  );

  return <AuthContext.Provider value={value}>{children}</AuthContext.Provider>;
}

export function useAuth(): AuthContextValue {
  const ctx = useContext(AuthContext);
  if (!ctx) {
    throw new Error('useAuth must be used inside AuthProvider');
  }
  return ctx;
}
