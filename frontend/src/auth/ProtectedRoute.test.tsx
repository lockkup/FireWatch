import { render, screen, waitFor } from "@testing-library/react";
import { MemoryRouter, Route, Routes } from "react-router-dom";
import { beforeEach, describe, expect, it, vi } from "vitest";

import * as authApi from "../api/auth";
import { AuthProvider } from "./AuthContext";
import { ProtectedRoute } from "./ProtectedRoute";

vi.mock("../api/auth");

const mockedAuthApi = vi.mocked(authApi);

function renderProtected(initialEntry: string) {
  return render(
    <MemoryRouter initialEntries={[initialEntry]}>
      <AuthProvider>
        <Routes>
          <Route path="/login" element={<div>หน้าเข้าสู่ระบบ</div>} />
          <Route element={<ProtectedRoute />}>
            <Route path="/alerts" element={<div>ศูนย์แจ้งเตือนไฟป่า (protected)</div>} />
          </Route>
        </Routes>
      </AuthProvider>
    </MemoryRouter>,
  );
}

describe("ProtectedRoute", () => {
  beforeEach(() => {
    mockedAuthApi.fetchCurrentUser.mockReset();
  });

  it("redirects an unauthenticated user to /login", async () => {
    mockedAuthApi.fetchCurrentUser.mockRejectedValue(new Error("401"));

    renderProtected("/alerts");

    await waitFor(() => expect(screen.getByText("หน้าเข้าสู่ระบบ")).toBeInTheDocument());
  });

  it("renders the protected route once authenticated", async () => {
    mockedAuthApi.fetchCurrentUser.mockResolvedValue({
      user_id: 1,
      username: "somchai",
      email: null,
      role: "viewer",
    });

    renderProtected("/alerts");

    await waitFor(() => expect(screen.getByText("ศูนย์แจ้งเตือนไฟป่า (protected)")).toBeInTheDocument());
  });

  it("shows a loading indicator before the session check resolves", () => {
    mockedAuthApi.fetchCurrentUser.mockReturnValue(new Promise(() => undefined));

    renderProtected("/alerts");

    expect(screen.getByRole("status")).toBeInTheDocument();
  });
});
