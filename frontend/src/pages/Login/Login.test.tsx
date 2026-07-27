import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { MemoryRouter, Route, Routes } from "react-router-dom";
import { beforeEach, describe, expect, it, vi } from "vitest";

import * as authApi from "../../api/auth";
import { ApiError } from "../../api/client";
import { AuthProvider } from "../../auth/AuthContext";
import { Login } from "./Login";

vi.mock("../../api/auth");

const mockedAuthApi = vi.mocked(authApi);

function renderLogin() {
  return render(
    <MemoryRouter initialEntries={["/login"]}>
      <AuthProvider>
        <Routes>
          <Route path="/login" element={<Login />} />
          <Route path="/" element={<div>หน้าแรก</div>} />
        </Routes>
      </AuthProvider>
    </MemoryRouter>,
  );
}

describe("Login", () => {
  beforeEach(() => {
    mockedAuthApi.fetchCurrentUser.mockRejectedValue(new Error("401"));
    mockedAuthApi.login.mockReset();
  });

  it("renders username and password fields with labels", async () => {
    renderLogin();
    await waitFor(() => expect(screen.getByLabelText("ชื่อผู้ใช้")).toBeInTheDocument());
    expect(screen.getByLabelText("รหัสผ่าน")).toBeInTheDocument();
  });

  it("navigates to / after a successful login", async () => {
    mockedAuthApi.login.mockResolvedValue({ user_id: 1, username: "somchai", email: null, role: "operator" });
    renderLogin();
    await waitFor(() => expect(screen.getByLabelText("ชื่อผู้ใช้")).toBeInTheDocument());

    fireEvent.change(screen.getByLabelText("ชื่อผู้ใช้"), { target: { value: "somchai" } });
    fireEvent.change(screen.getByLabelText("รหัสผ่าน"), { target: { value: "correct-horse-battery" } });
    fireEvent.click(screen.getByRole("button", { name: "เข้าสู่ระบบ" }));

    await waitFor(() => expect(screen.getByText("หน้าแรก")).toBeInTheDocument());
  });

  it("shows a safe error message on invalid credentials", async () => {
    mockedAuthApi.login.mockRejectedValue(new ApiError(401, "Invalid username or password."));
    renderLogin();
    await waitFor(() => expect(screen.getByLabelText("ชื่อผู้ใช้")).toBeInTheDocument());

    fireEvent.change(screen.getByLabelText("ชื่อผู้ใช้"), { target: { value: "somchai" } });
    fireEvent.change(screen.getByLabelText("รหัสผ่าน"), { target: { value: "wrong" } });
    fireEvent.click(screen.getByRole("button", { name: "เข้าสู่ระบบ" }));

    await waitFor(() => expect(screen.getByRole("alert")).toHaveTextContent("Invalid username or password."));
  });

  it("disables the submit button while submitting to prevent duplicate submissions", async () => {
    let resolveLogin: (value: authApi.CurrentUser) => void = () => undefined;
    mockedAuthApi.login.mockReturnValue(
      new Promise((resolve) => {
        resolveLogin = resolve;
      }),
    );
    renderLogin();
    await waitFor(() => expect(screen.getByLabelText("ชื่อผู้ใช้")).toBeInTheDocument());

    fireEvent.change(screen.getByLabelText("ชื่อผู้ใช้"), { target: { value: "somchai" } });
    fireEvent.change(screen.getByLabelText("รหัสผ่าน"), { target: { value: "correct-horse-battery" } });
    fireEvent.click(screen.getByRole("button", { name: "เข้าสู่ระบบ" }));

    await waitFor(() => expect(screen.getByRole("button")).toBeDisabled());
    resolveLogin({ user_id: 1, username: "somchai", email: null, role: "operator" });
  });
});
