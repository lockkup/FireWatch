import { createContext, useCallback, useContext, useEffect, useMemo, useState, type ReactNode } from "react";

import * as authApi from "../api/auth";
import type { CurrentUser } from "../api/auth";
import { setUnauthorizedHandler } from "../api/client";

export type AuthStatus = "loading" | "authenticated" | "unauthenticated";

interface AuthContextValue {
  status: AuthStatus;
  user: CurrentUser | null;
  login: (username: string, password: string) => Promise<void>;
  logout: () => Promise<void>;
}

const AuthContext = createContext<AuthContextValue | null>(null);

/** Cookie-session-backed authentication context (Phase 4A). Holds no
 * session/CSRF token itself -- the browser's HttpOnly session cookie and
 * readable CSRF cookie (set by POST /api/auth/login) are the only
 * credential storage, matching the backend's existing Phase 2.4a
 * design. On mount, confirms the current session via GET /api/auth/me
 * exactly once; a 401 from that call (or any later authenticated
 * request, via setUnauthorizedHandler) transitions to "unauthenticated",
 * which ProtectedRoute uses to redirect to /login. */
export function AuthProvider({ children }: { children: ReactNode }) {
  const [status, setStatus] = useState<AuthStatus>("loading");
  const [user, setUser] = useState<CurrentUser | null>(null);

  useEffect(() => {
    const controller = new AbortController();

    setUnauthorizedHandler(() => {
      setUser(null);
      setStatus("unauthenticated");
    });

    authApi
      .fetchCurrentUser(controller.signal)
      .then((currentUser) => {
        setUser(currentUser);
        setStatus("authenticated");
      })
      .catch(() => {
        setUser(null);
        setStatus("unauthenticated");
      });

    return () => {
      controller.abort();
      setUnauthorizedHandler(null);
    };
  }, []);

  const login = useCallback(async (username: string, password: string) => {
    const currentUser = await authApi.login(username, password);
    setUser(currentUser);
    setStatus("authenticated");
  }, []);

  const logout = useCallback(async () => {
    try {
      await authApi.logout();
    } finally {
      setUser(null);
      setStatus("unauthenticated");
    }
  }, []);

  const value = useMemo<AuthContextValue>(() => ({ status, user, login, logout }), [status, user, login, logout]);

  return <AuthContext.Provider value={value}>{children}</AuthContext.Provider>;
}

export function useAuth(): AuthContextValue {
  const context = useContext(AuthContext);
  if (!context) {
    throw new Error("useAuth() must be used within an <AuthProvider>");
  }
  return context;
}
