import { render, screen, waitFor } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";
import { beforeEach, describe, expect, it, vi } from "vitest";

import * as authApi from "./api/auth";
import * as operationalDashboardApi from "./api/operationalDashboard";
import { App } from "./App";

vi.mock("./api/auth");
vi.mock("./api/fireAlertNotifications", () => ({
  getFireAlertSummary: vi.fn().mockResolvedValue({
    unseen_count: 0,
    active_count: 0,
    open_count: 0,
    critical_open_count: 0,
    latest_alert_id: null,
    last_changed_at: null,
    last_seen_alert_id: null,
  }),
  listFireAlertUpdates: vi.fn().mockResolvedValue({ items: [], next_after_alert_id: 0, has_more: false }),
  markFireAlertsSeen: vi.fn(),
}));
vi.mock("./api/operationalDashboard");

const mockedAuthApi = vi.mocked(authApi);
const mockedDashboardApi = vi.mocked(operationalDashboardApi);

beforeEach(() => {
  mockedAuthApi.fetchCurrentUser.mockReset();
  mockedDashboardApi.getOperationalDashboard.mockReset().mockReturnValue(new Promise(() => undefined));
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
