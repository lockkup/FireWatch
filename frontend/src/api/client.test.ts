import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { ApiError, apiRequest, setUnauthorizedHandler } from "./client";

function jsonResponse(status: number, body: unknown): Response {
  return new Response(JSON.stringify(body), {
    status,
    headers: { "Content-Type": "application/json" },
  });
}

describe("apiRequest", () => {
  const originalFetch = globalThis.fetch;

  beforeEach(() => {
    document.cookie = "firewatch_csrf=; expires=Thu, 01 Jan 1970 00:00:00 UTC; path=/;";
    setUnauthorizedHandler(null);
  });

  afterEach(() => {
    globalThis.fetch = originalFetch;
    vi.restoreAllMocks();
  });

  it("calls the relative /api base path, never a hardcoded origin", async () => {
    const fetchMock = vi.fn().mockResolvedValue(jsonResponse(200, { ok: true }));
    globalThis.fetch = fetchMock as unknown as typeof fetch;

    await apiRequest("/fire-alerts");

    expect(fetchMock).toHaveBeenCalledWith(
      "/api/fire-alerts",
      expect.objectContaining({ method: "GET", credentials: "include" }),
    );
  });

  it("sends credentials: include on every request", async () => {
    const fetchMock = vi.fn().mockResolvedValue(jsonResponse(200, {}));
    globalThis.fetch = fetchMock as unknown as typeof fetch;

    await apiRequest("/auth/me");

    const [, init] = fetchMock.mock.calls[0];
    expect(init.credentials).toBe("include");
  });

  it("does not attach an X-CSRF-Token header on GET requests", async () => {
    document.cookie = "firewatch_csrf=some-token; path=/;";
    const fetchMock = vi.fn().mockResolvedValue(jsonResponse(200, {}));
    globalThis.fetch = fetchMock as unknown as typeof fetch;

    await apiRequest("/fire-alerts");

    const [, init] = fetchMock.mock.calls[0];
    expect(init.headers["x-csrf-token"]).toBeUndefined();
  });

  it("attaches the CSRF cookie value as X-CSRF-Token on a mutating request", async () => {
    document.cookie = "firewatch_csrf=my-csrf-value; path=/;";
    const fetchMock = vi.fn().mockResolvedValue(jsonResponse(200, {}));
    globalThis.fetch = fetchMock as unknown as typeof fetch;

    await apiRequest("/fire-alerts/1/acknowledge", { method: "POST" });

    const [, init] = fetchMock.mock.calls[0];
    expect(init.headers["x-csrf-token"]).toBe("my-csrf-value");
    expect(init.method).toBe("POST");
  });

  it("omits the CSRF header on a mutating request when no CSRF cookie is set", async () => {
    const fetchMock = vi.fn().mockResolvedValue(jsonResponse(200, {}));
    globalThis.fetch = fetchMock as unknown as typeof fetch;

    await apiRequest("/fire-alerts/1/acknowledge", { method: "POST" });

    const [, init] = fetchMock.mock.calls[0];
    expect(init.headers["x-csrf-token"]).toBeUndefined();
  });

  it("throws ApiError with the backend's safe detail message on a non-2xx response", async () => {
    const fetchMock = vi.fn().mockResolvedValue(jsonResponse(404, { detail: "Fire alert not found." }));
    globalThis.fetch = fetchMock as unknown as typeof fetch;

    await expect(apiRequest("/fire-alerts/999")).rejects.toMatchObject({
      status: 404,
      message: "Fire alert not found.",
    });
  });

  it("never surfaces raw response body text when it is not JSON", async () => {
    const fetchMock = vi.fn().mockResolvedValue(
      new Response("<html>Internal Server Error, password=hunter2</html>", { status: 500 }),
    );
    globalThis.fetch = fetchMock as unknown as typeof fetch;

    let caught: unknown;
    try {
      await apiRequest("/fire-alerts");
    } catch (error) {
      caught = error;
    }

    expect(caught).toBeInstanceOf(ApiError);
    expect(String((caught as ApiError).message)).not.toContain("hunter2");
    expect(String((caught as ApiError).message)).not.toContain("<html>");
  });

  it("throws a safe ApiError on a network failure", async () => {
    globalThis.fetch = vi.fn().mockRejectedValue(new TypeError("Failed to fetch")) as unknown as typeof fetch;

    await expect(apiRequest("/fire-alerts")).rejects.toBeInstanceOf(ApiError);
  });

  it("invokes the registered unauthorized handler on a 401 response", async () => {
    const handler = vi.fn();
    setUnauthorizedHandler(handler);
    globalThis.fetch = vi.fn().mockResolvedValue(jsonResponse(401, { detail: "unauthorized" })) as unknown as typeof fetch;

    await expect(apiRequest("/auth/me")).rejects.toBeInstanceOf(ApiError);
    expect(handler).toHaveBeenCalledOnce();
  });

  it("never logs tokens, cookies, or headers to the console", async () => {
    const consoleSpy = vi.spyOn(console, "log").mockImplementation(() => undefined);
    const errorSpy = vi.spyOn(console, "error").mockImplementation(() => undefined);
    document.cookie = "firewatch_csrf=super-secret-token; path=/;";
    globalThis.fetch = vi.fn().mockResolvedValue(jsonResponse(200, {})) as unknown as typeof fetch;

    await apiRequest("/fire-alerts/1/acknowledge", { method: "POST" });

    expect(consoleSpy).not.toHaveBeenCalled();
    expect(errorSpy).not.toHaveBeenCalled();
  });

  it("returns undefined for a 204 No Content response", async () => {
    globalThis.fetch = vi.fn().mockResolvedValue(new Response(null, { status: 204 })) as unknown as typeof fetch;

    await expect(apiRequest("/auth/logout", { method: "POST" })).resolves.toBeUndefined();
  });
});
