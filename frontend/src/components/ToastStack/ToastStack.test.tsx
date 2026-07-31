import { act } from "react";
import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import * as authApi from "../../api/auth";
import * as fireAlertNotificationsApi from "../../api/fireAlertNotifications";
import { AuthProvider } from "../../auth/AuthContext";
import { AlertNotificationProvider, useAlertNotifications } from "../../notifications/AlertNotificationContext";
import { ToastStack } from "./ToastStack";

vi.mock("../../api/auth");
vi.mock("../../api/fireAlertNotifications");

const mockedAuthApi = vi.mocked(authApi);
const mockedNotificationsApi = vi.mocked(fireAlertNotificationsApi);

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

function renderStack() {
  return render(
    <MemoryRouter>
      <AuthProvider>
        <AlertNotificationProvider>
          <ToastStack />
        </AlertNotificationProvider>
      </AuthProvider>
    </MemoryRouter>,
  );
}

beforeEach(() => {
  vi.useFakeTimers();
  mockedAuthApi.fetchCurrentUser.mockReset();
  mockedAuthApi.fetchCurrentUser.mockResolvedValue({
    user_id: 1,
    username: "tester",
    email: null,
    role: "operator",
  });
  mockedNotificationsApi.getFireAlertSummary.mockReset();
  mockedNotificationsApi.listFireAlertUpdates.mockReset();
  mockedNotificationsApi.markFireAlertsSeen.mockReset();
});

afterEach(() => {
  vi.clearAllTimers();
  vi.useRealTimers();
});

/** Drains pending microtasks (mock promise resolutions, React state
 * updates from those resolutions) deterministically -- rides the same
 * fake-timer-aware advance mechanism as `advanceTimers` below (a 0ms
 * advance still fully drains the microtask queue around it) instead of
 * a fixed-count Promise.resolve() loop, and is wrapped in `act()` so
 * the resulting React commit is guaranteed to have happened by the
 * time this resolves. */
async function flushMicrotasks() {
  await act(async () => {
    await vi.advanceTimersByTimeAsync(0);
  });
}

/** Advances the fake clock and, like `flushMicrotasks`, wraps the
 * advance in `act()` so every state update it triggers (poll-cycle
 * toasts, the auto-dismiss timeout) is committed before this resolves
 * -- without this wrapper, those updates land outside of any `act()`
 * call and are not guaranteed to be visible to a synchronous
 * assertion immediately afterward. */
async function advanceTimers(ms: number) {
  await act(async () => {
    await vi.advanceTimersByTimeAsync(ms);
  });
}

function MarkSeenTrigger({ alertId }: { alertId: number }) {
  const { markSeenThroughForClick } = useAlertNotifications();
  return <button onClick={() => void markSeenThroughForClick(alertId)}>trigger</button>;
}

describe("ToastStack", () => {
  it("renders nothing when there are no toasts or feedback", async () => {
    mockedNotificationsApi.getFireAlertSummary.mockResolvedValue(summary());
    const { container } = renderStack();
    await flushMicrotasks();
    expect(container.firstChild).toBeNull();
  });

  it("shows a toast for a new alert with critical styling and safe fields only", async () => {
    mockedNotificationsApi.getFireAlertSummary
      .mockResolvedValueOnce(summary({ latest_alert_id: 10, last_changed_at: "t0" }))
      .mockResolvedValue(summary({ latest_alert_id: 11, last_changed_at: "t1" }));
    mockedNotificationsApi.listFireAlertUpdates.mockResolvedValue({
      items: [
        {
          alert_id: 11,
          risk_evaluation_id: 1,
          hotspot_id: 1,
          monitoring_area_id: 1,
          zone_id: 1,
          alert_type: "fire_risk",
          severity: "critical",
          risk_score: 95,
          alert_status: "open",
          generation_policy_version: "phase3c-v1",
          created_at: "2026-07-28T01:00:00",
          updated_at: "2026-07-28T01:00:00",
          acknowledged_at: null,
          acknowledged_by: null,
          resolved_at: null,
          resolved_by: null,
        },
      ],
      next_after_alert_id: 11,
      has_more: false,
    });

    renderStack();
    await flushMicrotasks();
    await advanceTimers(30_000);
    await flushMicrotasks();

    expect(screen.getByText("แจ้งเตือนใหม่ #11")).toBeInTheDocument();
    expect(screen.getByText(/วิกฤต/)).toBeInTheDocument();
    expect(screen.getByText(/95/)).toBeInTheDocument();
  });

  it("auto-dismisses a toast after the visible period", async () => {
    mockedNotificationsApi.getFireAlertSummary
      .mockResolvedValueOnce(summary({ latest_alert_id: 10, last_changed_at: "t0" }))
      .mockResolvedValue(summary({ latest_alert_id: 11, last_changed_at: "t1" }));
    mockedNotificationsApi.listFireAlertUpdates.mockResolvedValue({
      items: [
        {
          alert_id: 11,
          risk_evaluation_id: 1,
          hotspot_id: 1,
          monitoring_area_id: 1,
          zone_id: 1,
          alert_type: "fire_risk",
          severity: "high",
          risk_score: 70,
          alert_status: "open",
          generation_policy_version: "phase3c-v1",
          created_at: "2026-07-28T01:00:00",
          updated_at: "2026-07-28T01:00:00",
          acknowledged_at: null,
          acknowledged_by: null,
          resolved_at: null,
          resolved_by: null,
        },
      ],
      next_after_alert_id: 11,
      has_more: false,
    });

    renderStack();
    await flushMicrotasks();
    await advanceTimers(30_000);
    await flushMicrotasks();
    expect(screen.getByText("แจ้งเตือนใหม่ #11")).toBeInTheDocument();

    await advanceTimers(8_000);
    await flushMicrotasks();
    expect(screen.queryByText("แจ้งเตือนใหม่ #11")).not.toBeInTheDocument();
  });

  it("closes a toast via the close button", async () => {
    mockedNotificationsApi.getFireAlertSummary
      .mockResolvedValueOnce(summary({ latest_alert_id: 10, last_changed_at: "t0" }))
      .mockResolvedValue(summary({ latest_alert_id: 11, last_changed_at: "t1" }));
    mockedNotificationsApi.listFireAlertUpdates.mockResolvedValue({
      items: [
        {
          alert_id: 11,
          risk_evaluation_id: 1,
          hotspot_id: 1,
          monitoring_area_id: 1,
          zone_id: 1,
          alert_type: "fire_risk",
          severity: "high",
          risk_score: 70,
          alert_status: "open",
          generation_policy_version: "phase3c-v1",
          created_at: "2026-07-28T01:00:00",
          updated_at: "2026-07-28T01:00:00",
          acknowledged_at: null,
          acknowledged_by: null,
          resolved_at: null,
          resolved_by: null,
        },
      ],
      next_after_alert_id: 11,
      has_more: false,
    });

    renderStack();
    await flushMicrotasks();
    await advanceTimers(30_000);
    await flushMicrotasks();
    expect(screen.getByText("แจ้งเตือนใหม่ #11")).toBeInTheDocument();

    fireEvent.click(screen.getByRole("button", { name: "ปิดการแจ้งเตือน" }));
    expect(screen.queryByText("แจ้งเตือนใหม่ #11")).not.toBeInTheDocument();
  });

  it("has an aria-live region", async () => {
    mockedNotificationsApi.getFireAlertSummary
      .mockResolvedValueOnce(summary({ latest_alert_id: 10, last_changed_at: "t0" }))
      .mockResolvedValue(summary({ latest_alert_id: 11, last_changed_at: "t1" }));
    mockedNotificationsApi.listFireAlertUpdates.mockResolvedValue({
      items: [
        {
          alert_id: 11,
          risk_evaluation_id: 1,
          hotspot_id: 1,
          monitoring_area_id: 1,
          zone_id: 1,
          alert_type: "fire_risk",
          severity: "high",
          risk_score: 70,
          alert_status: "open",
          generation_policy_version: "phase3c-v1",
          created_at: "2026-07-28T01:00:00",
          updated_at: "2026-07-28T01:00:00",
          acknowledged_at: null,
          acknowledged_by: null,
          resolved_at: null,
          resolved_by: null,
        },
      ],
      next_after_alert_id: 11,
      has_more: false,
    });

    renderStack();
    await flushMicrotasks();
    await advanceTimers(30_000);
    await flushMicrotasks();

    expect(screen.getByRole("status")).toHaveAttribute("aria-live", "polite");
  });

  it("shows retry feedback with a working retry action when mark-seen fails", async () => {
    vi.useRealTimers(); // waitFor() below needs real timers to progress
    mockedNotificationsApi.getFireAlertSummary.mockResolvedValue(summary());
    mockedNotificationsApi.listFireAlertUpdates.mockResolvedValue({
      items: [],
      next_after_alert_id: 0,
      has_more: false,
    });
    mockedNotificationsApi.markFireAlertsSeen
      .mockRejectedValueOnce(new Error("boom"))
      .mockResolvedValueOnce(summary({ last_seen_alert_id: 5 }));

    render(
      <MemoryRouter>
        <AuthProvider>
          <AlertNotificationProvider>
            <MarkSeenTrigger alertId={5} />
            <ToastStack />
          </AlertNotificationProvider>
        </AuthProvider>
      </MemoryRouter>,
    );
    // This test already switched to real timers above, so the fake-timer-
    // driven flushMicrotasks() helper can't run here -- wait on RTL's own
    // waitFor for the concrete effect (the first poll cycle's summary
    // fetch) instead of a blind flush.
    await waitFor(() => expect(mockedNotificationsApi.getFireAlertSummary).toHaveBeenCalled());

    fireEvent.click(screen.getByText("trigger"));
    await waitFor(() =>
      expect(screen.getByText("ไม่สามารถทำเครื่องหมายว่าเห็นแล้วได้ กรุณาลองใหม่")).toBeInTheDocument(),
    );

    fireEvent.click(screen.getByText("ลองใหม่"));
    await waitFor(() => expect(mockedNotificationsApi.markFireAlertsSeen).toHaveBeenCalledTimes(2));
    await waitFor(() =>
      expect(screen.queryByText("ไม่สามารถทำเครื่องหมายว่าเห็นแล้วได้ กรุณาลองใหม่")).not.toBeInTheDocument(),
    );
  });
});
