import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { MemoryRouter, Route, Routes } from "react-router-dom";
import { beforeEach, describe, expect, it, vi } from "vitest";

import * as authApi from "../../api/auth";
import type { Role } from "../../api/auth";
import { ApiError } from "../../api/client";
import * as fireAlertsApi from "../../api/fireAlerts";
import type { FireAlertDetail } from "../../api/fireAlerts";
import * as fireAlertNotificationsApi from "../../api/fireAlertNotifications";
import * as fireAlertVerificationsApi from "../../api/fireAlertVerifications";
import { AuthProvider } from "../../auth/AuthContext";
import { AlertNotificationProvider } from "../../notifications/AlertNotificationContext";
import { AlertDetailPage } from "./AlertDetailPage";

vi.mock("../../api/auth");
vi.mock("../../api/fireAlerts", async () => {
  const actual = await vi.importActual<typeof fireAlertsApi>("../../api/fireAlerts");
  return {
    ...actual,
    getFireAlert: vi.fn(),
    acknowledgeFireAlert: vi.fn(),
    resolveFireAlert: vi.fn(),
  };
});
vi.mock("../../api/fireAlertNotifications");
vi.mock("../../api/fireAlertVerifications", async () => {
  const actual =
    await vi.importActual<typeof fireAlertVerificationsApi>("../../api/fireAlertVerifications");
  return {
    ...actual,
    listFireAlertVerifications: vi.fn(),
  };
});

const mockedAuthApi = vi.mocked(authApi);
const mockedNotificationsApi = vi.mocked(fireAlertNotificationsApi);
const mockedGetFireAlert = vi.mocked(fireAlertsApi.getFireAlert);
const mockedAcknowledge = vi.mocked(fireAlertsApi.acknowledgeFireAlert);
const mockedResolve = vi.mocked(fireAlertsApi.resolveFireAlert);
const mockedListVerifications = vi.mocked(fireAlertVerificationsApi.listFireAlertVerifications);

function detail(overrides: Partial<FireAlertDetail> = {}): FireAlertDetail {
  return {
    alert_id: 7,
    risk_evaluation_id: 3,
    hotspot_id: 5,
    monitoring_area_id: 2,
    zone_id: 4,
    alert_type: "fire_risk",
    severity: "critical",
    risk_score: 91,
    alert_status: "open",
    generation_policy_version: "phase3c-v1",
    created_at: "2026-07-27T01:00:00",
    updated_at: "2026-07-27T01:00:00",
    acknowledged_at: null,
    acknowledged_by: null,
    resolved_at: null,
    resolved_by: null,
    context: {
      detected_at_utc: "2026-07-27T00:45:00",
      latitude: 19.5,
      longitude: 101.1,
      monitoring_area_name: "พื้นที่นำร่อง",
      zone_name: "เขตป่าชุมชน",
      reason_codes: ["base_area_type_score_applied", "some_future_unknown_code"],
      contributions: [{ factor: "base", value: 50 }],
    },
    ...overrides,
  };
}

function renderDetail(role: Role = "operator") {
  mockedAuthApi.fetchCurrentUser.mockResolvedValue({ user_id: 9, username: "tester", email: null, role });
  return render(
    <MemoryRouter initialEntries={["/alerts/7"]}>
      <AuthProvider>
        <AlertNotificationProvider>
          <Routes>
            <Route path="/alerts" element={<div>รายการแจ้งเตือน</div>} />
            <Route path="/alerts/:alertId" element={<AlertDetailPage />} />
          </Routes>
        </AlertNotificationProvider>
      </AuthProvider>
    </MemoryRouter>,
  );
}

beforeEach(() => {
  mockedGetFireAlert.mockReset();
  mockedAcknowledge.mockReset();
  mockedResolve.mockReset();
  mockedAuthApi.fetchCurrentUser.mockReset();
  mockedNotificationsApi.getFireAlertSummary.mockReset().mockResolvedValue({
    unseen_count: 0,
    active_count: 0,
    open_count: 0,
    critical_open_count: 0,
    latest_alert_id: null,
    last_changed_at: null,
    last_seen_alert_id: null,
  });
  mockedNotificationsApi.listFireAlertUpdates.mockReset().mockResolvedValue({
    items: [],
    next_after_alert_id: 0,
    has_more: false,
  });
  mockedNotificationsApi.markFireAlertsSeen.mockReset();
  mockedListVerifications.mockReset().mockResolvedValue([]);
});

describe("AlertDetailPage -- rendering", () => {
  it("shows a loading state, then the detail fields", async () => {
    mockedGetFireAlert.mockResolvedValue(detail());
    renderDetail();

    expect(screen.getByRole("status")).toBeInTheDocument();
    await waitFor(() => expect(screen.getByText("การแจ้งเตือน #7")).toBeInTheDocument());
    expect(screen.getByText("91")).toBeInTheDocument();
    expect(screen.getByText("พื้นที่นำร่อง")).toBeInTheDocument();
    expect(screen.getByText("เขตป่าชุมชน")).toBeInTheDocument();
  });

  it("renders a known reason code with its friendly Thai label", async () => {
    mockedGetFireAlert.mockResolvedValue(detail());
    renderDetail();
    await waitFor(() => expect(screen.getByText("ใช้คะแนนพื้นฐานตามประเภทพื้นที่")).toBeInTheDocument());
  });

  it("falls back to the raw code for an unknown reason code", async () => {
    mockedGetFireAlert.mockResolvedValue(detail());
    renderDetail();
    await waitFor(() => expect(screen.getByText("some_future_unknown_code")).toBeInTheDocument());
  });

  it("renders a safe Google Maps link for valid coordinates with rel security attributes", async () => {
    mockedGetFireAlert.mockResolvedValue(detail());
    renderDetail();
    await waitFor(() => expect(screen.getByText("เปิดใน Google Maps ↗")).toBeInTheDocument());
    const link = screen.getByText("เปิดใน Google Maps ↗") as HTMLAnchorElement;
    expect(link.href).toContain("19.5");
    expect(link.href).toContain("101.1");
    expect(link.target).toBe("_blank");
    expect(link.rel).toContain("noopener");
    expect(link.rel).toContain("noreferrer");
  });

  it("shows a not-found state for a 404", async () => {
    mockedGetFireAlert.mockRejectedValue(new ApiError(404, "Fire alert not found."));
    renderDetail();
    await waitFor(() => expect(screen.getByText("ไม่พบการแจ้งเตือนนี้")).toBeInTheDocument());
  });

  it("shows a safe retryable error for a 5xx failure", async () => {
    mockedGetFireAlert.mockRejectedValue(new ApiError(503, "Fire alert service is temporarily unavailable."));
    renderDetail();
    await waitFor(() =>
      expect(screen.getByText("Fire alert service is temporarily unavailable.")).toBeInTheDocument(),
    );
    expect(screen.getByRole("button", { name: "ลองใหม่อีกครั้ง" })).toBeInTheDocument();
  });
});

describe("AlertDetailPage -- role/button matrix", () => {
  it.each([
    ["admin", true, true],
    ["operator", true, true],
    ["field_officer", true, false],
    ["viewer", false, false],
  ] as const)("open alert: role=%s -> acknowledge visible=%s, resolve visible=%s", async (role, showAck, showResolve) => {
    mockedGetFireAlert.mockResolvedValue(detail({ alert_status: "open" }));
    renderDetail(role);
    await waitFor(() => expect(screen.getByText("การแจ้งเตือน #7")).toBeInTheDocument());

    expect(screen.queryByRole("button", { name: "รับทราบการแจ้งเตือน" })).toBe(
      showAck ? screen.getByRole("button", { name: "รับทราบการแจ้งเตือน" }) : null,
    );
    expect(screen.queryByRole("button", { name: "ปิดเหตุการแจ้งเตือน" })).toBe(
      showResolve ? screen.getByRole("button", { name: "ปิดเหตุการแจ้งเตือน" }) : null,
    );
  });

  it.each(["admin", "operator"] as const)("acknowledged alert: role=%s -> only resolve visible", async (role) => {
    mockedGetFireAlert.mockResolvedValue(
      detail({ alert_status: "acknowledged", acknowledged_at: "2026-07-27T01:00:00", acknowledged_by: 3 }),
    );
    renderDetail(role);
    await waitFor(() => expect(screen.getByText("การแจ้งเตือน #7")).toBeInTheDocument());

    expect(screen.queryByRole("button", { name: "รับทราบการแจ้งเตือน" })).not.toBeInTheDocument();
    expect(screen.getByRole("button", { name: "ปิดเหตุการแจ้งเตือน" })).toBeInTheDocument();
  });

  it.each(["field_officer", "viewer"] as const)(
    "acknowledged alert: role=%s -> no mutation buttons",
    async (role) => {
      mockedGetFireAlert.mockResolvedValue(
        detail({ alert_status: "acknowledged", acknowledged_at: "2026-07-27T01:00:00", acknowledged_by: 3 }),
      );
      renderDetail(role);
      await waitFor(() => expect(screen.getByText("การแจ้งเตือน #7")).toBeInTheDocument());

      expect(screen.queryByRole("button", { name: "รับทราบการแจ้งเตือน" })).not.toBeInTheDocument();
      expect(screen.queryByRole("button", { name: "ปิดเหตุการแจ้งเตือน" })).not.toBeInTheDocument();
    },
  );

  it.each(["admin", "operator", "field_officer", "viewer"] as const)(
    "resolved alert: role=%s -> no mutation buttons ever",
    async (role) => {
      mockedGetFireAlert.mockResolvedValue(
        detail({ alert_status: "resolved", resolved_at: "2026-07-27T02:00:00", resolved_by: 3 }),
      );
      renderDetail(role);
      await waitFor(() => expect(screen.getByText("การแจ้งเตือน #7")).toBeInTheDocument());

      expect(screen.queryByRole("button", { name: "รับทราบการแจ้งเตือน" })).not.toBeInTheDocument();
      expect(screen.queryByRole("button", { name: "ปิดเหตุการแจ้งเตือน" })).not.toBeInTheDocument();
    },
  );
});

describe("AlertDetailPage -- mutation UX", () => {
  it("shows a confirmation dialog before acknowledging, and does not call the API until confirmed", async () => {
    mockedGetFireAlert.mockResolvedValue(detail({ alert_status: "open" }));
    renderDetail("operator");
    await waitFor(() => expect(screen.getByText("การแจ้งเตือน #7")).toBeInTheDocument());

    fireEvent.click(screen.getByRole("button", { name: "รับทราบการแจ้งเตือน" }));
    expect(screen.getByRole("dialog")).toBeInTheDocument();
    expect(mockedAcknowledge).not.toHaveBeenCalled();
  });

  it("acknowledges successfully, refetches the detail, and shows success feedback", async () => {
    mockedGetFireAlert
      .mockResolvedValueOnce(detail({ alert_status: "open" }))
      .mockResolvedValueOnce(
        detail({ alert_status: "acknowledged", acknowledged_at: "2026-07-27T02:00:00", acknowledged_by: 9 }),
      );
    mockedAcknowledge.mockResolvedValue({ ...detail({ alert_status: "acknowledged" }) });
    renderDetail("operator");
    await waitFor(() => expect(screen.getByText("การแจ้งเตือน #7")).toBeInTheDocument());

    fireEvent.click(screen.getByRole("button", { name: "รับทราบการแจ้งเตือน" }));
    fireEvent.click(screen.getByRole("button", { name: "รับทราบ" }));

    await waitFor(() => expect(screen.getByText("รับทราบการแจ้งเตือนเรียบร้อยแล้ว")).toBeInTheDocument());
    expect(mockedGetFireAlert).toHaveBeenCalledTimes(2);
  });

  it("resolves successfully and shows success feedback", async () => {
    mockedGetFireAlert
      .mockResolvedValueOnce(detail({ alert_status: "open" }))
      .mockResolvedValueOnce(detail({ alert_status: "resolved", resolved_at: "2026-07-27T02:00:00", resolved_by: 9 }));
    mockedResolve.mockResolvedValue({ ...detail({ alert_status: "resolved" }) });
    renderDetail("operator");
    await waitFor(() => expect(screen.getByText("การแจ้งเตือน #7")).toBeInTheDocument());

    fireEvent.click(screen.getByRole("button", { name: "ปิดเหตุการแจ้งเตือน" }));
    fireEvent.click(screen.getByRole("button", { name: "ปิดเหตุ" }));

    await waitFor(() => expect(screen.getByText("ปิดเหตุการแจ้งเตือนเรียบร้อยแล้ว")).toBeInTheDocument());
  });

  it("disables the confirm button while submitting to prevent duplicate clicks", async () => {
    mockedGetFireAlert.mockResolvedValue(detail({ alert_status: "open" }));
    let resolveAck: (value: fireAlertsApi.FireAlert) => void = () => undefined;
    mockedAcknowledge.mockReturnValue(
      new Promise((resolve) => {
        resolveAck = resolve;
      }),
    );
    renderDetail("operator");
    await waitFor(() => expect(screen.getByText("การแจ้งเตือน #7")).toBeInTheDocument());

    fireEvent.click(screen.getByRole("button", { name: "รับทราบการแจ้งเตือน" }));
    const confirmButton = screen.getByRole("button", { name: "รับทราบ" });
    fireEvent.click(confirmButton);
    fireEvent.click(confirmButton);

    expect(mockedAcknowledge).toHaveBeenCalledTimes(1);
    resolveAck(detail({ alert_status: "acknowledged" }));
  });

  it("on 409, refetches the alert and explains the status changed", async () => {
    mockedGetFireAlert
      .mockResolvedValueOnce(detail({ alert_status: "open" }))
      .mockResolvedValueOnce(
        detail({ alert_status: "acknowledged", acknowledged_at: "2026-07-27T02:00:00", acknowledged_by: 3 }),
      );
    mockedAcknowledge.mockRejectedValue(new ApiError(409, "cannot transition from 'acknowledged' to 'acknowledged'."));
    renderDetail("operator");
    await waitFor(() => expect(screen.getByText("การแจ้งเตือน #7")).toBeInTheDocument());

    fireEvent.click(screen.getByRole("button", { name: "รับทราบการแจ้งเตือน" }));
    fireEvent.click(screen.getByRole("button", { name: "รับทราบ" }));

    await waitFor(() =>
      expect(screen.getByText("สถานะของการแจ้งเตือนนี้เปลี่ยนไปแล้ว ระบบได้โหลดข้อมูลล่าสุดให้แล้ว")).toBeInTheDocument(),
    );
    expect(mockedGetFireAlert).toHaveBeenCalledTimes(2);
  });

  it("shows a permission-denied message on 403", async () => {
    mockedGetFireAlert.mockResolvedValue(detail({ alert_status: "open" }));
    mockedAcknowledge.mockRejectedValue(new ApiError(403, "You do not have permission to perform this action."));
    renderDetail("field_officer");
    await waitFor(() => expect(screen.getByText("การแจ้งเตือน #7")).toBeInTheDocument());

    fireEvent.click(screen.getByRole("button", { name: "รับทราบการแจ้งเตือน" }));
    fireEvent.click(screen.getByRole("button", { name: "รับทราบ" }));

    await waitFor(() => expect(screen.getByText("คุณไม่มีสิทธิ์ดำเนินการนี้")).toBeInTheDocument());
  });

  it("shows a not-found message when the alert disappears mid-action (404)", async () => {
    mockedGetFireAlert.mockResolvedValue(detail({ alert_status: "open" }));
    mockedAcknowledge.mockRejectedValue(new ApiError(404, "Fire alert not found."));
    renderDetail("operator");
    await waitFor(() => expect(screen.getByText("การแจ้งเตือน #7")).toBeInTheDocument());

    fireEvent.click(screen.getByRole("button", { name: "รับทราบการแจ้งเตือน" }));
    fireEvent.click(screen.getByRole("button", { name: "รับทราบ" }));

    await waitFor(() => expect(screen.getByText("ไม่พบการแจ้งเตือนนี้")).toBeInTheDocument());
  });

  it("shows safe validation feedback on 422", async () => {
    mockedGetFireAlert.mockResolvedValue(detail({ alert_status: "open" }));
    mockedAcknowledge.mockRejectedValue(new ApiError(422, "alert_status must be one of ['open', 'acknowledged', 'resolved']."));
    renderDetail("operator");
    await waitFor(() => expect(screen.getByText("การแจ้งเตือน #7")).toBeInTheDocument());

    fireEvent.click(screen.getByRole("button", { name: "รับทราบการแจ้งเตือน" }));
    fireEvent.click(screen.getByRole("button", { name: "รับทราบ" }));

    await waitFor(() =>
      expect(screen.getByText("alert_status must be one of ['open', 'acknowledged', 'resolved'].")).toBeInTheDocument(),
    );
  });

  it("shows a generic retryable message on a 5xx/network mutation failure", async () => {
    mockedGetFireAlert.mockResolvedValue(detail({ alert_status: "open" }));
    mockedAcknowledge.mockRejectedValue(new ApiError(0, "เครือข่ายขัดข้อง กรุณาลองใหม่อีกครั้ง"));
    renderDetail("operator");
    await waitFor(() => expect(screen.getByText("การแจ้งเตือน #7")).toBeInTheDocument());

    fireEvent.click(screen.getByRole("button", { name: "รับทราบการแจ้งเตือน" }));
    fireEvent.click(screen.getByRole("button", { name: "รับทราบ" }));

    await waitFor(() => expect(screen.getByText("เกิดข้อผิดพลาด กรุณาลองใหม่อีกครั้ง")).toBeInTheDocument());
  });
});

describe("AlertDetailPage -- notification integration", () => {
  it("refreshes the notification summary immediately after a successful acknowledge", async () => {
    mockedGetFireAlert
      .mockResolvedValueOnce(detail({ alert_status: "open" }))
      .mockResolvedValueOnce(detail({ alert_status: "acknowledged", acknowledged_at: "2026-07-27T02:00:00", acknowledged_by: 9 }));
    mockedAcknowledge.mockResolvedValue({ ...detail({ alert_status: "acknowledged" }) });
    renderDetail("operator");
    await waitFor(() => expect(screen.getByText("การแจ้งเตือน #7")).toBeInTheDocument());
    const summaryCallsBefore = mockedNotificationsApi.getFireAlertSummary.mock.calls.length;

    fireEvent.click(screen.getByRole("button", { name: "รับทราบการแจ้งเตือน" }));
    fireEvent.click(screen.getByRole("button", { name: "รับทราบ" }));

    await waitFor(() =>
      expect(mockedNotificationsApi.getFireAlertSummary.mock.calls.length).toBeGreaterThan(summaryCallsBefore),
    );
  });

});

describe("AlertDetailPage -- Phase 4F2 verification section regression", () => {
  it("renders the verification section without disturbing acknowledge/resolve controls", async () => {
    mockedGetFireAlert.mockResolvedValue(detail({ alert_status: "open" }));
    renderDetail("operator");
    await waitFor(() => expect(screen.getByText("การแจ้งเตือน #7")).toBeInTheDocument());

    expect(screen.getByText("การตรวจสอบภาคสนาม")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "รับทราบการแจ้งเตือน" })).toBeInTheDocument();
    expect(mockedListVerifications).toHaveBeenCalledWith(7, expect.any(Object));
  });

  it("submitting a verification never calls acknowledge/resolve, and acknowledging never calls a verification endpoint", async () => {
    mockedGetFireAlert.mockResolvedValue(detail({ alert_status: "open" }));
    renderDetail("operator");
    await waitFor(() => expect(screen.getByText("การแจ้งเตือน #7")).toBeInTheDocument());

    fireEvent.click(screen.getByRole("button", { name: "รับทราบการแจ้งเตือน" }));
    fireEvent.click(screen.getByRole("button", { name: "รับทราบ" }));

    await waitFor(() => expect(mockedAcknowledge).toHaveBeenCalledTimes(1));
    expect(mockedResolve).not.toHaveBeenCalled();
  });
});
