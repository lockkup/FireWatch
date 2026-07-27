import { act, render, screen, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import * as authApi from "../api/auth";
import * as fireAlertNotificationsApi from "../api/fireAlertNotifications";
import { AuthProvider } from "../auth/AuthContext";
import { AlertNotificationProvider, useAlertNotifications } from "./AlertNotificationContext";

vi.mock("../api/auth");
vi.mock("../api/fireAlertNotifications");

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

function Probe() {
  const ctx = useAlertNotifications();
  return (
    <div>
      <span data-testid="unseen">{ctx.summary?.unseen_count ?? "none"}</span>
      <span data-testid="invalidation">{ctx.invalidationVersion}</span>
      <span data-testid="feedback">{ctx.actionFeedback ? ctx.actionFeedback.alertId : "none"}</span>
      <button onClick={() => void ctx.markAllSeen()}>mark-all</button>
      <button onClick={() => void ctx.markSeenThroughForClick(5)}>mark-one</button>
      <button onClick={() => ctx.refreshSummaryNow()}>refresh</button>
    </div>
  );
}

function renderProbe() {
  return render(
    <AuthProvider>
      <AlertNotificationProvider>
        <Probe />
      </AlertNotificationProvider>
    </AuthProvider>,
  );
}

beforeEach(() => {
  mockedAuthApi.fetchCurrentUser.mockReset();
  mockedNotificationsApi.getFireAlertSummary.mockReset();
  mockedNotificationsApi.listFireAlertUpdates.mockReset();
  mockedNotificationsApi.markFireAlertsSeen.mockReset();
  mockedNotificationsApi.listFireAlertUpdates.mockResolvedValue({
    items: [],
    next_after_alert_id: 0,
    has_more: false,
  });
});

afterEach(() => {
  vi.useRealTimers();
});

describe("AlertNotificationProvider", () => {
  it("does not poll while unauthenticated", async () => {
    mockedAuthApi.fetchCurrentUser.mockRejectedValue(new Error("401"));
    renderProbe();

    await waitFor(() => expect(mockedAuthApi.fetchCurrentUser).toHaveBeenCalled());
    expect(mockedNotificationsApi.getFireAlertSummary).not.toHaveBeenCalled();
  });

  it("starts polling once authenticated and shows the server unseen count", async () => {
    mockedAuthApi.fetchCurrentUser.mockResolvedValue({
      user_id: 1,
      username: "tester",
      email: null,
      role: "operator",
    });
    mockedNotificationsApi.getFireAlertSummary.mockResolvedValue(summary({ unseen_count: 3 }));

    renderProbe();

    await waitFor(() => expect(screen.getByTestId("unseen").textContent).toBe("3"));
  });

  it("badge reflects fresh server state on every mount -- nothing is cached client-side", async () => {
    mockedAuthApi.fetchCurrentUser.mockResolvedValue({
      user_id: 1,
      username: "tester",
      email: null,
      role: "operator",
    });
    mockedNotificationsApi.getFireAlertSummary.mockResolvedValueOnce(summary({ unseen_count: 5 }));
    const { unmount } = renderProbe();
    await waitFor(() => expect(screen.getByTestId("unseen").textContent).toBe("5"));
    unmount();

    // A second mount (e.g. after logout/login) re-reads from the server
    // and reflects whatever it says now, even if different.
    mockedNotificationsApi.getFireAlertSummary.mockResolvedValueOnce(summary({ unseen_count: 0 }));
    renderProbe();
    await waitFor(() => expect(screen.getByTestId("unseen").textContent).toBe("0"));
  });

  it("markAllSeen calls markFireAlertsSeen with the latest_alert_id", async () => {
    mockedAuthApi.fetchCurrentUser.mockResolvedValue({
      user_id: 1,
      username: "tester",
      email: null,
      role: "operator",
    });
    mockedNotificationsApi.getFireAlertSummary.mockResolvedValue(summary({ latest_alert_id: 42 }));
    mockedNotificationsApi.markFireAlertsSeen.mockResolvedValue(summary({ last_seen_alert_id: 42 }));

    renderProbe();
    await waitFor(() => expect(mockedNotificationsApi.getFireAlertSummary).toHaveBeenCalled());

    act(() => {
      screen.getByText("mark-all").click();
    });

    await waitFor(() => expect(mockedNotificationsApi.markFireAlertsSeen).toHaveBeenCalledWith(42));
  });

  it("markSeenThroughForClick never throws and records safe feedback on failure", async () => {
    mockedAuthApi.fetchCurrentUser.mockResolvedValue({
      user_id: 1,
      username: "tester",
      email: null,
      role: "operator",
    });
    mockedNotificationsApi.getFireAlertSummary.mockResolvedValue(summary());
    mockedNotificationsApi.markFireAlertsSeen.mockRejectedValue(new Error("network error"));

    renderProbe();
    await waitFor(() => expect(mockedNotificationsApi.getFireAlertSummary).toHaveBeenCalled());

    act(() => {
      screen.getByText("mark-one").click();
    });

    await waitFor(() => expect(screen.getByTestId("feedback").textContent).toBe("5"));
    // Badge state is untouched -- never falsified locally.
    expect(screen.getByTestId("unseen").textContent).toBe("0");
  });

  it("refreshSummaryNow triggers an immediate re-fetch", async () => {
    mockedAuthApi.fetchCurrentUser.mockResolvedValue({
      user_id: 1,
      username: "tester",
      email: null,
      role: "operator",
    });
    mockedNotificationsApi.getFireAlertSummary.mockResolvedValue(summary({ unseen_count: 1 }));

    renderProbe();
    await waitFor(() => expect(mockedNotificationsApi.getFireAlertSummary).toHaveBeenCalledTimes(1));

    act(() => {
      screen.getByText("refresh").click();
    });

    await waitFor(() => expect(mockedNotificationsApi.getFireAlertSummary).toHaveBeenCalledTimes(2));
  });

  it("bumps invalidationVersion only when last_changed_at actually changes", async () => {
    mockedAuthApi.fetchCurrentUser.mockResolvedValue({
      user_id: 1,
      username: "tester",
      email: null,
      role: "operator",
    });
    mockedNotificationsApi.getFireAlertSummary
      .mockResolvedValueOnce(summary({ last_changed_at: "2026-07-28T01:00:00" }))
      .mockResolvedValueOnce(summary({ last_changed_at: "2026-07-28T02:00:00" }));

    renderProbe();
    await waitFor(() => expect(screen.getByTestId("invalidation").textContent).toBe("1"));

    act(() => {
      screen.getByText("refresh").click();
    });

    await waitFor(() => expect(screen.getByTestId("invalidation").textContent).toBe("2"));
  });
});
