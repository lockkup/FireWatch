import { render, screen, waitFor } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";
import { beforeEach, describe, expect, it, vi } from "vitest";

import * as authApi from "./api/auth";
import type { Role } from "./api/auth";
import * as monitoringAreasApi from "./api/monitoringAreas";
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
vi.mock("./api/monitoringAreas");
vi.mock("./api/monitoringZones", () => ({
  listMonitoringZones: vi.fn().mockResolvedValue([]),
}));

const mockedAuthApi = vi.mocked(authApi);
const mockedDashboardApi = vi.mocked(operationalDashboardApi);
const mockedMonitoringAreasApi = vi.mocked(monitoringAreasApi);

function mockUser(role: Role) {
  return { user_id: 1, username: "somchai", email: null, role };
}

beforeEach(() => {
  mockedAuthApi.fetchCurrentUser.mockReset();
  mockedDashboardApi.getOperationalDashboard.mockReset().mockReturnValue(new Promise(() => undefined));
  mockedMonitoringAreasApi.listMonitoringAreas.mockReset().mockResolvedValue([]);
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

  it("still redirects an unknown route to / (App.tsx's existing catch-all fallback) for an authenticated user", async () => {
    mockedAuthApi.fetchCurrentUser.mockResolvedValue({
      user_id: 1,
      username: "somchai",
      email: null,
      role: "viewer",
    });
    mockedDashboardApi.getOperationalDashboard.mockResolvedValue({
      generated_at_utc: "2026-07-27T01:00:00",
      alert_summary: {
        unseen_count: 0,
        active_count: 0,
        open_count: 0,
        critical_open_count: 0,
        latest_alert_id: null,
        last_changed_at: null,
        last_seen_alert_id: null,
      },
      active_alerts_by_severity: { low: 0, watch: 0, medium: 0, high: 0, critical: 0 },
      alerts_by_status: { open: 0, acknowledged: 0, resolved: 0 },
      recent_alerts: [],
      provider_sync_statuses: [],
      risk_evaluation_worker_status: null,
      alert_generation_worker_status: null,
    });
    renderApp("/this-route-does-not-exist");

    await waitFor(() => expect(screen.getByText("อัปเดตล่าสุด:", { exact: false })).toBeInTheDocument());
    const link = screen.getByText("ภาพรวม").closest("a");
    expect(link).toHaveAttribute("aria-current", "page");
  });
});

describe("App routing -- Phase 4D monitoring pages", () => {
  it("redirects an unauthenticated visitor to /login from /monitoring-areas", async () => {
    mockedAuthApi.fetchCurrentUser.mockRejectedValue(new Error("401"));
    renderApp("/monitoring-areas");
    await waitFor(() => expect(screen.getByLabelText("ชื่อผู้ใช้")).toBeInTheDocument());
  });

  it("shows the sidebar's monitoring-area management link, pointing at the real route, for an operator", async () => {
    mockedAuthApi.fetchCurrentUser.mockResolvedValue(mockUser("operator"));
    renderApp("/");

    await waitFor(() => expect(screen.getByText("จัดการเขตพื้นที่")).toBeInTheDocument());
    const navLink = screen.getByText("จัดการเขตพื้นที่").closest("a");
    expect(navLink).toHaveAttribute("href", "/monitoring-areas");
  });

  it("hides the monitoring-area management link for a viewer, whom the backend denies at the API level", async () => {
    mockedAuthApi.fetchCurrentUser.mockResolvedValue(mockUser("viewer"));
    renderApp("/");

    await waitFor(() => expect(screen.getByText("ศูนย์แจ้งเตือนไฟป่า")).toBeInTheDocument());
    expect(screen.queryByText("จัดการเขตพื้นที่")).not.toBeInTheDocument();
  });

  it("renders the real monitoring-area list page at /monitoring-areas for an authenticated operator", async () => {
    mockedAuthApi.fetchCurrentUser.mockResolvedValue(mockUser("operator"));
    renderApp("/monitoring-areas");

    await waitFor(() => expect(screen.getByText("พื้นที่เฝ้าระวัง")).toBeInTheDocument());
    expect(mockedMonitoringAreasApi.listMonitoringAreas).toHaveBeenCalled();
  });

  it("the Dashboard route's zone-creation entry point is a real link to /monitoring-areas, not a mock modal trigger", async () => {
    mockedAuthApi.fetchCurrentUser.mockResolvedValue(mockUser("operator"));
    mockedDashboardApi.getOperationalDashboard.mockResolvedValue({
      generated_at_utc: "2026-07-27T01:00:00",
      alert_summary: {
        unseen_count: 0,
        active_count: 0,
        open_count: 0,
        critical_open_count: 0,
        latest_alert_id: null,
        last_changed_at: null,
        last_seen_alert_id: null,
      },
      active_alerts_by_severity: { low: 0, watch: 0, medium: 0, high: 0, critical: 0 },
      alerts_by_status: { open: 0, acknowledged: 0, resolved: 0 },
      recent_alerts: [],
      provider_sync_statuses: [],
      risk_evaluation_worker_status: null,
      alert_generation_worker_status: null,
    });
    renderApp("/");

    await waitFor(() => expect(screen.getByText("เพิ่มเขตพื้นที่")).toBeInTheDocument());
    const link = screen.getByText("เพิ่มเขตพื้นที่").closest("a");
    expect(link).toHaveAttribute("href", "/monitoring-areas");
    // No mock modal ever opens -- there is no dialog, and the old mock
    // save-confirmation text never appears (see scopeGuards.test.ts for
    // the source-level proof that MonitoringZoneModal is gone entirely).
    expect(screen.queryByRole("dialog")).not.toBeInTheDocument();
    expect(screen.queryByText(/บันทึกเขต/)).not.toBeInTheDocument();
  });
});
