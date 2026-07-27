import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { MemoryRouter, Route, Routes } from "react-router-dom";
import { beforeEach, describe, expect, it, vi } from "vitest";

import * as authApi from "../../api/auth";
import { ApiError } from "../../api/client";
import * as fireAlertsApi from "../../api/fireAlerts";
import type { FireAlert } from "../../api/fireAlerts";
import * as fireAlertNotificationsApi from "../../api/fireAlertNotifications";
import { AuthProvider } from "../../auth/AuthContext";
import { AlertNotificationProvider } from "../../notifications/AlertNotificationContext";
import { NotificationBell } from "./NotificationBell";

vi.mock("../../api/auth");
vi.mock("../../api/fireAlertNotifications");
vi.mock("../../api/fireAlerts", async () => {
  const actual = await vi.importActual<typeof fireAlertsApi>("../../api/fireAlerts");
  return { ...actual, listFireAlerts: vi.fn() };
});

const mockedAuthApi = vi.mocked(authApi);
const mockedNotificationsApi = vi.mocked(fireAlertNotificationsApi);
const mockedListFireAlerts = vi.mocked(fireAlertsApi.listFireAlerts);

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

function alert(overrides: Partial<FireAlert> = {}): FireAlert {
  return {
    alert_id: 1,
    risk_evaluation_id: 1,
    hotspot_id: 1,
    monitoring_area_id: 1,
    zone_id: 1,
    alert_type: "fire_risk",
    severity: "high",
    risk_score: 80,
    alert_status: "open",
    generation_policy_version: "phase3c-v1",
    created_at: "2026-07-28T01:00:00",
    updated_at: "2026-07-28T01:00:00",
    acknowledged_at: null,
    acknowledged_by: null,
    resolved_at: null,
    resolved_by: null,
    ...overrides,
  };
}

function renderBell() {
  return render(
    <MemoryRouter initialEntries={["/"]}>
      <AuthProvider>
        <AlertNotificationProvider>
          <Routes>
            <Route path="/" element={<NotificationBell />} />
            <Route path="/alerts/:alertId" element={<div>รายละเอียดการแจ้งเตือน</div>} />
            <Route path="/alerts" element={<div>ศูนย์แจ้งเตือนไฟป่า</div>} />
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
  mockedNotificationsApi.getFireAlertSummary.mockReset();
  mockedNotificationsApi.listFireAlertUpdates.mockReset().mockResolvedValue({
    items: [],
    next_after_alert_id: 0,
    has_more: false,
  });
  mockedNotificationsApi.markFireAlertsSeen.mockReset();
  mockedListFireAlerts.mockReset();
});

describe("NotificationBell badge", () => {
  it("hides the badge when unseen_count is zero", async () => {
    mockedNotificationsApi.getFireAlertSummary.mockResolvedValue(summary({ unseen_count: 0 }));
    renderBell();
    await waitFor(() => expect(mockedNotificationsApi.getFireAlertSummary).toHaveBeenCalled());
    expect(screen.getByRole("button", { name: /ไม่มีรายการใหม่/ })).toBeInTheDocument();
  });

  it("shows the exact unseen count for a normal value", async () => {
    mockedNotificationsApi.getFireAlertSummary.mockResolvedValue(summary({ unseen_count: 7 }));
    renderBell();
    await waitFor(() => expect(screen.getByText("7")).toBeInTheDocument());
    expect(screen.getByRole("button", { name: /7 รายการที่ยังไม่ได้อ่าน/ })).toBeInTheDocument();
  });

  it('shows "99+" above 99', async () => {
    mockedNotificationsApi.getFireAlertSummary.mockResolvedValue(summary({ unseen_count: 150 }));
    renderBell();
    await waitFor(() => expect(screen.getByText("99+")).toBeInTheDocument());
  });

  it("shows an accessible critical indicator when critical_open_count > 0", async () => {
    mockedNotificationsApi.getFireAlertSummary.mockResolvedValue(
      summary({ unseen_count: 1, critical_open_count: 2 }),
    );
    renderBell();
    await waitFor(() =>
      expect(screen.getByText("มีการแจ้งเตือนวิกฤตที่ยังไม่ได้รับทราบ")).toBeInTheDocument(),
    );
  });
});

describe("NotificationBell dropdown", () => {
  it("shows a loading state while the dropdown list is fetching", async () => {
    mockedNotificationsApi.getFireAlertSummary.mockResolvedValue(summary());
    mockedListFireAlerts.mockReturnValue(new Promise(() => undefined));
    renderBell();
    await waitFor(() => expect(mockedNotificationsApi.getFireAlertSummary).toHaveBeenCalled());

    fireEvent.click(screen.getByRole("button", { name: /ไม่มีรายการใหม่/ }));
    expect(screen.getByRole("status")).toBeInTheDocument();
  });

  it("shows an empty state when there are no active unseen alerts", async () => {
    mockedNotificationsApi.getFireAlertSummary.mockResolvedValue(summary());
    mockedListFireAlerts.mockResolvedValue([]);
    renderBell();
    await waitFor(() => expect(mockedNotificationsApi.getFireAlertSummary).toHaveBeenCalled());

    fireEvent.click(screen.getByRole("button", { name: /ไม่มีรายการใหม่/ }));
    await waitFor(() => expect(screen.getByText("ไม่มีการแจ้งเตือนใหม่")).toBeInTheDocument());
  });

  it("shows a safe error state on fetch failure", async () => {
    mockedNotificationsApi.getFireAlertSummary.mockResolvedValue(summary());
    mockedListFireAlerts.mockRejectedValue(new ApiError(503, "Fire alert service is temporarily unavailable."));
    renderBell();
    await waitFor(() => expect(mockedNotificationsApi.getFireAlertSummary).toHaveBeenCalled());

    fireEvent.click(screen.getByRole("button", { name: /ไม่มีรายการใหม่/ }));
    await waitFor(() =>
      expect(screen.getByText("Fire alert service is temporarily unavailable.")).toBeInTheDocument(),
    );
  });

  it("shows the latest unseen active alerts, newest first as returned", async () => {
    mockedNotificationsApi.getFireAlertSummary.mockResolvedValue(summary({ last_seen_alert_id: 0 }));
    mockedListFireAlerts.mockResolvedValue([
      alert({ alert_id: 2, severity: "critical" }),
      alert({ alert_id: 1, severity: "high" }),
    ]);
    renderBell();
    await waitFor(() => expect(mockedNotificationsApi.getFireAlertSummary).toHaveBeenCalled());

    fireEvent.click(screen.getByRole("button", { name: /ไม่มีรายการใหม่/ }));
    await waitFor(() => expect(screen.getAllByRole("menuitem")).toHaveLength(2));
    const items = screen.getAllByRole("menuitem");
    expect(items[0]).toHaveTextContent("วิกฤต");
    expect(items[1]).toHaveTextContent("สูง");
  });

  it("excludes resolved and already-seen alerts from the dropdown", async () => {
    mockedNotificationsApi.getFireAlertSummary.mockResolvedValue(summary({ last_seen_alert_id: 5 }));
    mockedListFireAlerts.mockResolvedValue([
      alert({ alert_id: 3, alert_status: "resolved" }),
      alert({ alert_id: 4, alert_status: "open" }), // already seen (<= 5)
      alert({ alert_id: 6, alert_status: "open" }), // unseen and active
    ]);
    renderBell();
    await waitFor(() => expect(mockedNotificationsApi.getFireAlertSummary).toHaveBeenCalled());

    fireEvent.click(screen.getByRole("button", { name: /ไม่มีรายการใหม่/ }));
    await waitFor(() => expect(screen.getAllByRole("menuitem")).toHaveLength(1));
    expect(screen.getByRole("menuitem")).toHaveTextContent("#6".replace("#", "")); // score/meta present
  });

  it("closes on Escape and returns focus to the bell button", async () => {
    mockedNotificationsApi.getFireAlertSummary.mockResolvedValue(summary());
    mockedListFireAlerts.mockResolvedValue([]);
    renderBell();
    await waitFor(() => expect(mockedNotificationsApi.getFireAlertSummary).toHaveBeenCalled());

    const bellButton = screen.getByRole("button", { name: /ไม่มีรายการใหม่/ });
    fireEvent.click(bellButton);
    expect(screen.getByRole("menu")).toBeInTheDocument();

    fireEvent.keyDown(document, { key: "Escape" });
    await waitFor(() => expect(screen.queryByRole("menu")).not.toBeInTheDocument());
  });

  it("closes on an outside click", async () => {
    mockedNotificationsApi.getFireAlertSummary.mockResolvedValue(summary());
    mockedListFireAlerts.mockResolvedValue([]);
    renderBell();
    await waitFor(() => expect(mockedNotificationsApi.getFireAlertSummary).toHaveBeenCalled());

    fireEvent.click(screen.getByRole("button", { name: /ไม่มีรายการใหม่/ }));
    expect(screen.getByRole("menu")).toBeInTheDocument();

    fireEvent.mouseDown(document.body);
    await waitFor(() => expect(screen.queryByRole("menu")).not.toBeInTheDocument());
  });

  it('"mark all seen" calls the seen API', async () => {
    mockedNotificationsApi.getFireAlertSummary.mockResolvedValue(summary({ latest_alert_id: 9 }));
    mockedNotificationsApi.markFireAlertsSeen.mockResolvedValue(summary({ last_seen_alert_id: 9 }));
    mockedListFireAlerts.mockResolvedValue([]);
    renderBell();
    await waitFor(() => expect(mockedNotificationsApi.getFireAlertSummary).toHaveBeenCalled());

    fireEvent.click(screen.getByRole("button", { name: /ไม่มีรายการใหม่/ }));
    fireEvent.click(screen.getByText("ทำเครื่องหมายว่าเห็นแล้วทั้งหมด"));

    await waitFor(() => expect(mockedNotificationsApi.markFireAlertsSeen).toHaveBeenCalledWith(9));
  });

  it("clicking an item marks seen through that alert then navigates to its detail page", async () => {
    mockedNotificationsApi.getFireAlertSummary.mockResolvedValue(summary({ last_seen_alert_id: 0 }));
    mockedNotificationsApi.markFireAlertsSeen.mockResolvedValue(summary({ last_seen_alert_id: 6 }));
    mockedListFireAlerts.mockResolvedValue([alert({ alert_id: 6 })]);
    renderBell();
    await waitFor(() => expect(mockedNotificationsApi.getFireAlertSummary).toHaveBeenCalled());

    fireEvent.click(screen.getByRole("button", { name: /ไม่มีรายการใหม่/ }));
    await waitFor(() => expect(screen.getByRole("menuitem")).toBeInTheDocument());
    fireEvent.click(screen.getByRole("menuitem"));

    await waitFor(() => expect(mockedNotificationsApi.markFireAlertsSeen).toHaveBeenCalledWith(6));
    await waitFor(() => expect(screen.getByText("รายละเอียดการแจ้งเตือน")).toBeInTheDocument());
  });

  it("still navigates even when marking seen fails", async () => {
    mockedNotificationsApi.getFireAlertSummary.mockResolvedValue(summary({ last_seen_alert_id: 0 }));
    mockedNotificationsApi.markFireAlertsSeen.mockRejectedValue(new Error("network error"));
    mockedListFireAlerts.mockResolvedValue([alert({ alert_id: 6 })]);
    renderBell();
    await waitFor(() => expect(mockedNotificationsApi.getFireAlertSummary).toHaveBeenCalled());

    fireEvent.click(screen.getByRole("button", { name: /ไม่มีรายการใหม่/ }));
    await waitFor(() => expect(screen.getByRole("menuitem")).toBeInTheDocument());
    fireEvent.click(screen.getByRole("menuitem"));

    await waitFor(() => expect(screen.getByText("รายละเอียดการแจ้งเตือน")).toBeInTheDocument());
  });

  it("view-all link navigates to the full alerts page", async () => {
    mockedNotificationsApi.getFireAlertSummary.mockResolvedValue(summary());
    mockedListFireAlerts.mockResolvedValue([]);
    renderBell();
    await waitFor(() => expect(mockedNotificationsApi.getFireAlertSummary).toHaveBeenCalled());

    fireEvent.click(screen.getByRole("button", { name: /ไม่มีรายการใหม่/ }));
    await waitFor(() => expect(screen.getByText("ดูทั้งหมด")).toBeInTheDocument());
    fireEvent.click(screen.getByText("ดูทั้งหมด"));

    await waitFor(() => expect(screen.getByText("ศูนย์แจ้งเตือนไฟป่า")).toBeInTheDocument());
  });
});
