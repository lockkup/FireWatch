/**
 * Typed client for the committed backend auth contract (Phase 2.4a/2.4b
 * -- backend/app/api/endpoints/auth.py, backend/app/schemas/auth.py).
 * Uses exactly the three existing endpoints; invents nothing.
 */
import { apiRequest } from "./client";

export type Role = "admin" | "operator" | "field_officer" | "viewer";

/** Matches backend CurrentUserResponse exactly. */
export interface CurrentUser {
  user_id: number;
  username: string;
  email: string | null;
  role: Role;
}

interface LoginResponse {
  user: CurrentUser;
}

export function fetchCurrentUser(signal?: AbortSignal): Promise<CurrentUser> {
  return apiRequest<CurrentUser>("/auth/me", { signal });
}

export async function login(username: string, password: string): Promise<CurrentUser> {
  const response = await apiRequest<LoginResponse>("/auth/login", {
    method: "POST",
    body: { username, password },
  });
  return response.user;
}

export function logout(): Promise<void> {
  return apiRequest<void>("/auth/logout", { method: "POST" });
}
