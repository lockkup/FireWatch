import { render, screen, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import * as authApi from "../api/auth";
import { apiRequest, setUnauthorizedHandler } from "../api/client";
import { AuthProvider, useAuth } from "./AuthContext";

vi.mock("../api/auth");

const mockedAuthApi = vi.mocked(authApi);

function Probe() {
  const { status, user } = useAuth();
  return (
    <div>
      <span data-testid="status">{status}</span>
      <span data-testid="user">{user?.username ?? ""}</span>
    </div>
  );
}

describe("AuthProvider", () => {
  beforeEach(() => {
    mockedAuthApi.fetchCurrentUser.mockReset();
    mockedAuthApi.login.mockReset();
    mockedAuthApi.logout.mockReset();
  });

  afterEach(() => {
    setUnauthorizedHandler(null);
  });

  it("starts in the loading state", () => {
    mockedAuthApi.fetchCurrentUser.mockReturnValue(new Promise(() => undefined));
    render(
      <AuthProvider>
        <Probe />
      </AuthProvider>,
    );
    expect(screen.getByTestId("status").textContent).toBe("loading");
  });

  it("becomes authenticated when GET /api/auth/me succeeds", async () => {
    mockedAuthApi.fetchCurrentUser.mockResolvedValue({
      user_id: 1,
      username: "somchai",
      email: null,
      role: "operator",
    });

    render(
      <AuthProvider>
        <Probe />
      </AuthProvider>,
    );

    await waitFor(() => expect(screen.getByTestId("status").textContent).toBe("authenticated"));
    expect(screen.getByTestId("user").textContent).toBe("somchai");
  });

  it("becomes unauthenticated when GET /api/auth/me fails (e.g. no session)", async () => {
    mockedAuthApi.fetchCurrentUser.mockRejectedValue(new Error("401"));

    render(
      <AuthProvider>
        <Probe />
      </AuthProvider>,
    );

    await waitFor(() => expect(screen.getByTestId("status").textContent).toBe("unauthenticated"));
  });

  it("flips to unauthenticated when any later authenticated request returns 401 (session expired)", async () => {
    mockedAuthApi.fetchCurrentUser.mockResolvedValue({
      user_id: 1,
      username: "somchai",
      email: null,
      role: "operator",
    });

    render(
      <AuthProvider>
        <Probe />
      </AuthProvider>,
    );
    await waitFor(() => expect(screen.getByTestId("status").textContent).toBe("authenticated"));

    const originalFetch = globalThis.fetch;
    globalThis.fetch = vi.fn().mockResolvedValue(new Response(JSON.stringify({ detail: "expired" }), { status: 401 }));
    try {
      await apiRequest("/fire-alerts").catch(() => undefined);
    } finally {
      globalThis.fetch = originalFetch;
    }

    await waitFor(() => expect(screen.getByTestId("status").textContent).toBe("unauthenticated"));
  });
});
