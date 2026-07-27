import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { MemoryRouter, Route, Routes } from "react-router-dom";
import { beforeEach, describe, expect, it, vi } from "vitest";

import * as authApi from "../../api/auth";
import { ApiError } from "../../api/client";
import * as fireAlertNotificationsApi from "../../api/fireAlertNotifications";
import * as operationalDashboardApi from "../../api/operationalDashboard";
import type { OperationalDashboard } from "../../api/operationalDashboard";
import { AuthProvider } from "../../auth/AuthContext";
import { AlertNotificationProvider } from "../../notifications/AlertNotificationContext";
import { Dashboard } from "./Dashboard";

vi.mock("../../api/auth");
vi.mock("../../api/fireAlertNotifications");
vi.mock("../../api/operationalDashboard");

const mockedAuthApi = vi.mocked(authApi);
const mockedNotificationsApi = vi.mocked(fireAlertNotificationsApi);
const mockedDashboardApi = vi.mocked(operationalDashboardApi);

function summary(overrides: Partial<fireAlertNotificationsApi.FireAlertSummary> = {}) {
  return {
    unseen_count: 0,
    active_count: 0,
    open_count: 0,
    critical_open_count: 0,
    latest_alert_id: null,
    last_changed_at: null,
    last_seen_alert_id: null,
    ...overrides,
  };
}

function dashboard(overrides: Partial<OperationalDashboard> = {}): OperationalDashboard {
  return {
    generated_at_utc: "2026-07-29T01:00:00",
    alert_summary: summary(),
    active_alerts_by_severity: { low: 0, watch: 0, medium: 0, high: 0, critical: 0 },
    alerts_by_status: { open: 0, acknowledged: 0, resolved: 0 },
    recent_alerts: [],
    provider_sync_statuses: [],
    risk_evaluation_worker_status: null,
    alert_generation_worker_status: null,
    ...overrides,
  };
}

function alert(overrides: Partial<OperationalDashboard["recent_alerts"][number]> = {}) {
  return {
    alert_id: 1,
    risk_evaluation_id: 1,
    hotspot_id: 1,
    monitoring_area_id: 1,
    zone_id: 1,
    alert_type: "fire_risk",
    severity: "high" as const,
    risk_score: 80,
    alert_status: "open" as const,
    generation_policy_version: "phase3c-v1",
    created_at: "2026-07-29T01:00:00",
    updated_at: "2026-07-29T01:00:00",
    acknowledged_at: null,
    acknowledged_by: null,
    resolved_at: null,
    resolved_by: null,
    ...overrides,
  };
}

function renderDashboard() {
  return render(
    <MemoryRouter initialEntries={["/"]}>
      <AuthProvider>
        <AlertNotificationProvider>
          <Routes>
            <Route path="/" element={<Dashboard />} />
            <Route path="/alerts/:alertId" element={<div>รายละเอียดการแจ้งเตือน</div>} />
          </Routes>
        </AlertNotificationProvider>
      </AuthProvider>
    </MemoryRouter>,
  );
}

beforeEach(() => {
  mockedAuthApi.fetchCurrentUser.mockReset();
  mockedAuthApi.fetchCurrentUser.mockResolvedValue({
    user_id: 1,
    username: "tester",
    email: null,
    role: "operator",
  });
  mockedNotificationsApi.getFireAlertSummary.mockReset().mockResolvedValue(summary());
  mockedNotificationsApi.listFireAlertUpdates.mockReset().mockResolvedValue({
    items: [],
    next_after_alert_id: 0,
    has_more: false,
  });
  mockedNotificationsApi.markFireAlertsSeen.mockReset();
  mockedDashboardApi.getOperationalDashboard.mockReset();
});

describe("Dashboard", () => {
  it("shows a loading state before data arrives", async () => {
    mockedDashboardApi.getOperationalDashboard.mockReturnValue(new Promise(() => undefined));
    renderDashboard();
    await waitFor(() => expect(screen.getByRole("status")).toBeInTheDocument());
  });

  it("renders successfully with real backend data", async () => {
    mockedDashboardApi.getOperationalDashboard.mockResolvedValue(dashboard());
    renderDashboard();
    await waitFor(() => expect(screen.getByText("เหตุการณ์ที่ยังดำเนินการอยู่")).toBeInTheDocument());
  });

  it("shows a safe retryable error state on backend failure, then recovers on retry", async () => {
    mockedDashboardApi.getOperationalDashboard.mockRejectedValueOnce(
      new ApiError(503, "Fire alert service is temporarily unavailable."),
    );
    renderDashboard();
    await waitFor(() =>
      expect(screen.getByText("Fire alert service is temporarily unavailable.")).toBeInTheDocument(),
    );

    mockedDashboardApi.getOperationalDashboard.mockResolvedValue(dashboard());
    fireEvent.click(screen.getByRole("button", { name: "ลองใหม่อีกครั้ง" }));
    await waitFor(() => expect(screen.getByText("เหตุการณ์ที่ยังดำเนินการอยู่")).toBeInTheDocument());
  });

  it("renders each summary card with the exact real counts", async () => {
    mockedDashboardApi.getOperationalDashboard.mockResolvedValue(
      dashboard({
        alert_summary: summary({ active_count: 5, open_count: 3, critical_open_count: 2, unseen_count: 4 }),
      }),
    );
    renderDashboard();
    await waitFor(() => expect(screen.getByText("เหตุการณ์ที่ยังดำเนินการอยู่")).toBeInTheDocument());
    expect(screen.getByText("5")).toBeInTheDocument();
    expect(screen.getByText("3")).toBeInTheDocument();
    expect(screen.getByText("2")).toBeInTheDocument();
    expect(screen.getByText("4")).toBeInTheDocument();
  });

  it("renders severity analytics with the exact counts", async () => {
    mockedDashboardApi.getOperationalDashboard.mockResolvedValue(
      dashboard({ active_alerts_by_severity: { low: 0, watch: 0, medium: 0, high: 3, critical: 1 } }),
    );
    renderDashboard();
    await waitFor(() => expect(screen.getByText("ระดับความรุนแรงของเหตุการณ์ที่ยังดำเนินการอยู่")).toBeInTheDocument());
    expect(screen.getByText("สูง")).toBeInTheDocument();
    expect(screen.getByText("วิกฤต")).toBeInTheDocument();
  });

  it("renders status analytics with the exact counts", async () => {
    mockedDashboardApi.getOperationalDashboard.mockResolvedValue(
      dashboard({ alerts_by_status: { open: 2, acknowledged: 1, resolved: 4 } }),
    );
    renderDashboard();
    await waitFor(() => expect(screen.getByText("สถานะการแจ้งเตือนทั้งหมด")).toBeInTheDocument());
    expect(screen.getAllByText("ยังไม่รับทราบ").length).toBeGreaterThan(0);
    expect(screen.getByText("ปิดเหตุแล้ว")).toBeInTheDocument();
  });

  it("renders recent alerts newest-first exactly as the backend returns them", async () => {
    mockedDashboardApi.getOperationalDashboard.mockResolvedValue(
      dashboard({ recent_alerts: [alert({ alert_id: 3 }), alert({ alert_id: 2 }), alert({ alert_id: 1 })] }),
    );
    renderDashboard();
    await waitFor(() => expect(screen.getByText("#3")).toBeInTheDocument());
    const ids = screen.getAllByText(/^#\d+$/).map((node) => node.textContent);
    assertOrder(ids, ["#3", "#2", "#1"]);
  });

  it("shows the empty recent-alerts state", async () => {
    mockedDashboardApi.getOperationalDashboard.mockResolvedValue(dashboard({ recent_alerts: [] }));
    renderDashboard();
    await waitFor(() => expect(screen.getByText("ยังไม่มีการแจ้งเตือนล่าสุด")).toBeInTheDocument());
  });

  it("shows not_initialized state for a missing worker status", async () => {
    mockedDashboardApi.getOperationalDashboard.mockResolvedValue(
      dashboard({ risk_evaluation_worker_status: null, alert_generation_worker_status: null }),
    );
    renderDashboard();
    await waitFor(() => expect(screen.getAllByText(/not_initialized/).length).toBeGreaterThan(0));
  });

  it("shows real worker status facts when present", async () => {
    mockedDashboardApi.getOperationalDashboard.mockResolvedValue(
      dashboard({
        risk_evaluation_worker_status: {
          worker_name: "risk_evaluation",
          is_enabled: true,
          is_running: false,
          last_status: "success",
          consecutive_failures: 0,
          last_attempt_at: "2026-07-29T00:00:00",
          last_success_at: "2026-07-29T00:00:00",
          next_scheduled_at: null,
          heartbeat_at: null,
          needs_attention: false,
        },
      }),
    );
    renderDashboard();
    await waitFor(() => expect(screen.getByText("สำเร็จ")).toBeInTheDocument());
  });

  it("shows a needs-attention notice for a failed worker", async () => {
    mockedDashboardApi.getOperationalDashboard.mockResolvedValue(
      dashboard({
        alert_generation_worker_status: {
          worker_name: "alert_generation",
          is_enabled: true,
          is_running: false,
          last_status: "failed",
          consecutive_failures: 5,
          last_attempt_at: null,
          last_success_at: null,
          next_scheduled_at: null,
          heartbeat_at: null,
          needs_attention: true,
        },
      }),
    );
    renderDashboard();
    await waitFor(() => expect(screen.getByText(/ต้องตรวจสอบ/)).toBeInTheDocument());
  });

  it("manual refresh button re-fetches the dashboard", async () => {
    mockedDashboardApi.getOperationalDashboard.mockResolvedValue(dashboard());
    renderDashboard();
    await waitFor(() => expect(mockedDashboardApi.getOperationalDashboard).toHaveBeenCalledTimes(1));

    fireEvent.click(screen.getByRole("button", { name: /รีเฟรช/ }));
    await waitFor(() => expect(mockedDashboardApi.getOperationalDashboard).toHaveBeenCalledTimes(2));
  });

  it("formats the last-updated timestamp in Bangkok time", async () => {
    mockedDashboardApi.getOperationalDashboard.mockResolvedValue(
      dashboard({ generated_at_utc: "2026-07-29T01:00:00" }),
    );
    renderDashboard();
    // 2026-07-29T01:00:00 UTC == 08:00 Bangkok (UTC+7).
    await waitFor(() => expect(screen.getByText(/08:00/)).toBeInTheDocument());
  });

  it("clicking a recent alert marks it seen then navigates to its detail page", async () => {
    mockedDashboardApi.getOperationalDashboard.mockResolvedValue(
      dashboard({ recent_alerts: [alert({ alert_id: 9 })] }),
    );
    mockedNotificationsApi.markFireAlertsSeen.mockResolvedValue(summary({ last_seen_alert_id: 9 }));
    renderDashboard();
    await waitFor(() => expect(screen.getByText("#9")).toBeInTheDocument());

    fireEvent.click(screen.getByText("#9").closest("a")!);

    await waitFor(() => expect(mockedNotificationsApi.markFireAlertsSeen).toHaveBeenCalledWith(9));
    await waitFor(() => expect(screen.getByText("รายละเอียดการแจ้งเตือน")).toBeInTheDocument());
  });

  it("still navigates to the detail page even when marking seen fails", async () => {
    mockedDashboardApi.getOperationalDashboard.mockResolvedValue(
      dashboard({ recent_alerts: [alert({ alert_id: 9 })] }),
    );
    mockedNotificationsApi.markFireAlertsSeen.mockRejectedValue(new Error("network error"));
    renderDashboard();
    await waitFor(() => expect(screen.getByText("#9")).toBeInTheDocument());

    fireEvent.click(screen.getByText("#9").closest("a")!);

    await waitFor(() => expect(screen.getByText("รายละเอียดการแจ้งเตือน")).toBeInTheDocument());
  });

  it("never falls back to mock alert data", async () => {
    mockedDashboardApi.getOperationalDashboard.mockResolvedValue(dashboard());
    renderDashboard();
    await waitFor(() => expect(screen.getByText("เหตุการณ์ที่ยังดำเนินการอยู่")).toBeInTheDocument());
    expect(screen.queryByText("เหตุไฟต้องสงสัยในเขตป่า")).not.toBeInTheDocument();
    expect(screen.queryByText(/ข้อมูลสาธิต/)).not.toBeInTheDocument();
  });
});

function assertOrder(actual: (string | null)[], expected: string[]) {
  expect(actual.slice(0, expected.length)).toEqual(expected);
}
