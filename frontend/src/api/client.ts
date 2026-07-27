/**
 * Shared, CSRF-aware API client (Phase 4A). Every feature API module
 * (auth, fire alerts, ...) must call `apiRequest()` from here rather than
 * calling `fetch()` directly or reading/writing cookies itself.
 *
 * - Base path is never a hardcoded origin: `VITE_API_BASE_URL` if set,
 *   otherwise the relative `/api` (proxied to the backend by the Vite
 *   dev server in development -- see vite.config.ts -- and by a real
 *   reverse proxy in any deployed environment).
 * - Every request sends `credentials: "include"` so the existing
 *   server-side session cookie (set by POST /api/auth/login) is used --
 *   no session or CSRF token is ever read from or written to
 *   localStorage/sessionStorage.
 * - Every mutating request (anything but GET/HEAD) echoes the CSRF
 *   cookie's value back as the `X-CSRF-Token` header, matching the
 *   backend's existing double-submit CSRF convention exactly (see
 *   backend/app/api/deps.py `require_csrf` and
 *   backend/app/core/security.py `csrf_cookie_kwargs`, which documents
 *   that this cookie is deliberately non-httpOnly so a frontend can read
 *   it). This is the one, single place that reads the CSRF cookie --
 *   feature modules never read cookies themselves.
 * - Never logs tokens, cookies, request headers, credentials, or raw
 *   backend exception bodies -- only a safe `detail` string already
 *   curated by the backend (see backend's HTTPException usage) is ever
 *   surfaced, and only by returning/throwing it, never via console.*.
 */

// Mirrors the backend's default cookie/header names exactly (see
// backend/app/core/config.py Settings.AUTH_CSRF_COOKIE_NAME and
// backend/app/api/deps.py _CSRF_HEADER_NAME) -- these are public,
// well-known contract names, not secrets.
const CSRF_COOKIE_NAME = "firewatch_csrf";
const CSRF_HEADER_NAME = "x-csrf-token";

const API_BASE = (import.meta.env.VITE_API_BASE_URL as string | undefined) ?? "/api";

const GENERIC_NETWORK_ERROR_MESSAGE = "เครือข่ายขัดข้อง กรุณาลองใหม่อีกครั้ง";
const GENERIC_SERVER_ERROR_MESSAGE = "เกิดข้อผิดพลาดที่เซิร์ฟเวอร์ กรุณาลองใหม่อีกครั้ง";

export class ApiError extends Error {
  readonly status: number;

  constructor(status: number, message: string) {
    super(message);
    this.name = "ApiError";
    this.status = status;
  }
}

export type ApiMethod = "GET" | "POST" | "PUT" | "DELETE";

export interface ApiRequestOptions {
  method?: ApiMethod;
  body?: unknown;
  signal?: AbortSignal;
}

type UnauthorizedHandler = () => void;

let unauthorizedHandler: UnauthorizedHandler | null = null;

/** Registered once by AuthProvider so a 401 from any request (not only
 * the initial "who am I" check) transitions the app to the unauthenticated
 * state -- this is the app's one canonical "session expired" behavior. */
export function setUnauthorizedHandler(handler: UnauthorizedHandler | null): void {
  unauthorizedHandler = handler;
}

function readCookie(name: string): string | null {
  const prefix = `${name}=`;
  for (const part of document.cookie.split(";")) {
    const trimmed = part.trim();
    if (trimmed.startsWith(prefix)) {
      return decodeURIComponent(trimmed.slice(prefix.length));
    }
  }
  return null;
}

function isMutatingMethod(method: ApiMethod): boolean {
  return method !== "GET";
}

async function safeReadErrorDetail(response: Response): Promise<string> {
  try {
    const data: unknown = await response.json();
    if (data && typeof data === "object" && typeof (data as { detail?: unknown }).detail === "string") {
      return (data as { detail: string }).detail;
    }
  } catch {
    // Body was not JSON (or empty) -- fall through to the generic
    // message. Never surfaces raw response text.
  }
  return GENERIC_SERVER_ERROR_MESSAGE;
}

export async function apiRequest<T>(path: string, options: ApiRequestOptions = {}): Promise<T> {
  const method = options.method ?? "GET";
  const headers: Record<string, string> = {};
  let body: string | undefined;

  if (options.body !== undefined) {
    headers["Content-Type"] = "application/json";
    body = JSON.stringify(options.body);
  }

  if (isMutatingMethod(method)) {
    const csrfToken = readCookie(CSRF_COOKIE_NAME);
    if (csrfToken) {
      headers[CSRF_HEADER_NAME] = csrfToken;
    }
  }

  let response: Response;
  try {
    response = await fetch(`${API_BASE}${path}`, {
      method,
      headers,
      body,
      credentials: "include",
      signal: options.signal,
    });
  } catch (error) {
    if (error instanceof DOMException && error.name === "AbortError") {
      throw error;
    }
    throw new ApiError(0, GENERIC_NETWORK_ERROR_MESSAGE);
  }

  if (response.status === 401) {
    unauthorizedHandler?.();
  }

  if (!response.ok) {
    throw new ApiError(response.status, await safeReadErrorDetail(response));
  }

  if (response.status === 204) {
    return undefined as T;
  }

  return (await response.json()) as T;
}
