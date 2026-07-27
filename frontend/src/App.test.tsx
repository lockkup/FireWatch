import { render, screen, waitFor } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";
import { beforeEach, describe, expect, it, vi } from "vitest";

import * as authApi from "./api/auth";
import { App } from "./App";

vi.mock("./api/auth");
vi.mock("./components/MonitoringMapCard/MonitoringMapCard", () => ({
  MonitoringMapCard: () => null,
}));

const mockedAuthApi = vi.mocked(authApi);

beforeEach(() => {
  mockedAuthApi.fetchCurrentUser.mockReset();
});

function renderApp(initialEntry: string) {
  return render(
    <MemoryRouter initialEntries={[initialEntry]}>
      <App />
    </MemoryRouter>,
  );
}

describe("App routing", () => {
  it("redirects an unauthenticated visitor to /login from /alerts", async () => {
    mockedAuthApi.fetchCurrentUser.mockRejectedValue(new Error("401"));
    renderApp("/alerts");
    await waitFor(() => expect(screen.getByLabelText("ชื่อผู้ใช้")).toBeInTheDocument());
  });

  it("redirects an unauthenticated visitor to /login from /", async () => {
    mockedAuthApi.fetchCurrentUser.mockRejectedValue(new Error("401"));
    renderApp("/");
    await waitFor(() => expect(screen.getByLabelText("ชื่อผู้ใช้")).toBeInTheDocument());
  });

  it("shows the Alert Center nav item, linking to /alerts, once authenticated", async () => {
    mockedAuthApi.fetchCurrentUser.mockResolvedValue({
      user_id: 1,
      username: "somchai",
      email: null,
      role: "viewer",
    });
    renderApp("/");

    await waitFor(() => expect(screen.getByText("ศูนย์แจ้งเตือนไฟป่า")).toBeInTheDocument());
    const navLink = screen.getByText("ศูนย์แจ้งเตือนไฟป่า").closest("a");
    expect(navLink).toHaveAttribute("href", "/alerts");
  });

  it("renders the Alert Center list page at /alerts for an authenticated viewer", async () => {
    mockedAuthApi.fetchCurrentUser.mockResolvedValue({
      user_id: 1,
      username: "somchai",
      email: null,
      role: "viewer",
    });
    renderApp("/alerts");

    await waitFor(() => expect(screen.getAllByText("ศูนย์แจ้งเตือนไฟป่า").length).toBeGreaterThan(0));
  });
});
