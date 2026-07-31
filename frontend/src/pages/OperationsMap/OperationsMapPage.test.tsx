import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { MemoryRouter, Route, Routes } from "react-router-dom";
import { beforeEach, describe, expect, it, vi } from "vitest";

import * as authApi from "../../api/auth";
import { ApiError } from "../../api/client";
import * as fireAlertNotificationsApi from "../../api/fireAlertNotifications";
import * as operationalMapApi from "../../api/operationalMap";
import type { OperationalMap, OperationalMapEvent } from "../../api/operationalMap";
import { AuthProvider } from "../../auth/AuthContext";
import { AlertNotificationProvider } from "../../notifications/AlertNotificationContext";
import { OperationsMapPage } from "./OperationsMapPage";

vi.mock("react-leaflet", () => ({
  MapContainer: ({ children }: { children?: React.ReactNode }) => <div data-testid="map-container">{children}</div>,
  TileLayer: () => <div data-testid="tile-layer" />,
  GeoJSON: () => <div data-testid="geojson-layer" />,
  Circle: () => <div data-testid="circle-layer" />,
  CircleMarker: ({ eventHandlers }: { eventHandlers?: { click?: () => void } }) => (
    <button type="button" data-testid="event-marker" onClick={() => eventHandlers?.click?.()} />
  ),
}));

vi.mock("../../api/auth");
vi.mock("../../api/fireAlertNotifications");
vi.mock("../../api/operationalMap");

const mockedAuthApi = vi.mocked(authApi);
const mockedNotificationsApi = vi.mocked(fireAlertNotificationsApi);
const mockedGetOperationalMap = vi.mocked(operationalMapApi.getOperationalMap);

mockedAuthApi.fetchCurrentUser = vi.fn().mockResolvedValue({
  user_id: 1,
  username: "tester",
  email: null,
  role: "operator",
});

function defaultSummary() {
  return {
    unseen_count: 0,
    active_count: 0,
    open_count: 0,
    critical_open_count: 0,
    latest_alert_id: null,
    last_changed_at: null,
    last_seen_alert_id: null,
  };
}

function event(overrides: Partial<OperationalMapEvent> = {}): OperationalMapEvent {
  return {
    risk_evaluation_id: 1,
    hotspot_id: 1,
    monitoring_area_id: 1,
    zone_id: 1,
    latitude: 18.5,
    longitude: 100.5,
    detected_at_utc: "2026-07-29T06:00:00",
    risk_level: "high",
    final_score: 75,
    evaluation_status: "scored",
    policy_version: "phase3a-v1",
    alert_id: null,
    alert_status: null,
    alert_severity: null,
    ...overrides,
  };
}

function mapResponse(overrides: Partial<OperationalMap> = {}): OperationalMap {
  return {
    generated_at_utc: "2026-07-29T09:00:00",
    monitoring_areas: [],
    monitoring_zones: [],
    events: [],
    configuration_error_count: 0,
    truncated: false,
    ...overrides,
  };
}

function deferred<T>() {
  let resolve!: (value: T) => void;
  let reject!: (reason?: unknown) => void;
  const promise = new Promise<T>((res, rej) => {
    resolve = res;
    reject = rej;
  });
  return { promise, resolve, reject };
}

function renderPage() {
  return render(
    <MemoryRouter initialEntries={["/map"]}>
      <AuthProvider>
        <AlertNotificationProvider>
          <Routes>
            <Route path="/map" element={<OperationsMapPage />} />
            <Route path="/alerts/:alertId" element={<div>รายละเอียดการแจ้งเตือน</div>} />
          </Routes>
        </AlertNotificationProvider>
      </AuthProvider>
    </MemoryRouter>,
  );
}

beforeEach(() => {
  mockedGetOperationalMap.mockReset();
  mockedGetOperationalMap.mockResolvedValue(mapResponse());
  mockedNotificationsApi.getFireAlertSummary.mockReset().mockResolvedValue(defaultSummary());
  mockedNotificationsApi.listFireAlertUpdates.mockReset().mockResolvedValue({
    items: [],
    next_after_alert_id: 0,
    has_more: false,
  });
  mockedNotificationsApi.markFireAlertsSeen.mockReset();
});

describe("OperationsMapPage -- loading / success / empty / error", () => {
  it("shows a loading state while the request is pending", () => {
    mockedGetOperationalMap.mockReturnValue(new Promise(() => undefined));
    renderPage();
    expect(screen.getByRole("status", { name: "" }) || screen.getAllByRole("status")[0]).toBeTruthy();
  });

  it("shows the real typed response once loaded", async () => {
    mockedGetOperationalMap.mockResolvedValue(
      mapResponse({ events: [event({ risk_evaluation_id: 5, hotspot_id: 42, final_score: 88, risk_level: "critical" })] }),
    );
    renderPage();
    await waitFor(() => expect(screen.getByText("#42")).toBeInTheDocument());
    expect(screen.getAllByText("วิกฤต").length).toBeGreaterThan(0);
  });

  it("shows an empty state when no events are returned", async () => {
    mockedGetOperationalMap.mockResolvedValue(mapResponse({ events: [] }));
    renderPage();
    await waitFor(() => expect(screen.getByText("ไม่พบเหตุการณ์ตามเงื่อนไขที่เลือก")).toBeInTheDocument());
  });

  it("shows a safe error message with a retry button on failure", async () => {
    mockedGetOperationalMap.mockRejectedValue(new ApiError(503, "Operational map service is temporarily unavailable."));
    renderPage();
    await waitFor(() =>
      expect(screen.getByText("Operational map service is temporarily unavailable.")).toBeInTheDocument(),
    );
    expect(screen.getByRole("button", { name: "ลองใหม่อีกครั้ง" })).toBeInTheDocument();
  });

  it("retry re-issues the request", async () => {
    mockedGetOperationalMap.mockRejectedValueOnce(new ApiError(503, "unavailable"));
    renderPage();
    await waitFor(() => expect(screen.getByText("unavailable")).toBeInTheDocument());

    mockedGetOperationalMap.mockResolvedValueOnce(mapResponse());
    fireEvent.click(screen.getByRole("button", { name: "ลองใหม่อีกครั้ง" }));
    await waitFor(() => expect(mockedGetOperationalMap).toHaveBeenCalledTimes(2));
  });
});

describe("OperationsMapPage -- filters", () => {
  it("sends the monitoring area filter as a positive integer", async () => {
    renderPage();
    await waitFor(() => expect(mockedGetOperationalMap).toHaveBeenCalledTimes(1));

    fireEvent.change(screen.getByLabelText("พื้นที่เฝ้าระวัง (รหัส)"), { target: { value: "3" } });
    await waitFor(() => expect(mockedGetOperationalMap).toHaveBeenCalledTimes(2));
    expect(mockedGetOperationalMap.mock.calls[1][0]).toMatchObject({ monitoring_area_id: 3 });
  });

  it("sends the risk_level filter", async () => {
    renderPage();
    await waitFor(() => expect(mockedGetOperationalMap).toHaveBeenCalledTimes(1));

    fireEvent.change(screen.getByLabelText("ระดับความเสี่ยง"), { target: { value: "critical" } });
    await waitFor(() => expect(mockedGetOperationalMap).toHaveBeenCalledTimes(2));
    expect(mockedGetOperationalMap.mock.calls[1][0]).toMatchObject({ risk_level: "critical" });
  });

  it("sends the alert_status filter", async () => {
    renderPage();
    await waitFor(() => expect(mockedGetOperationalMap).toHaveBeenCalledTimes(1));

    fireEvent.change(screen.getByLabelText("สถานะการแจ้งเตือน"), { target: { value: "open" } });
    await waitFor(() => expect(mockedGetOperationalMap).toHaveBeenCalledTimes(2));
    expect(mockedGetOperationalMap.mock.calls[1][0]).toMatchObject({ alert_status: "open" });
  });

  it("sends alert_only=true when the checkbox is checked", async () => {
    renderPage();
    await waitFor(() => expect(mockedGetOperationalMap).toHaveBeenCalledTimes(1));

    fireEvent.click(screen.getByLabelText("แสดงเฉพาะจุดที่มีการแจ้งเตือน"));
    await waitFor(() => expect(mockedGetOperationalMap).toHaveBeenCalledTimes(2));
    expect(mockedGetOperationalMap.mock.calls[1][0]).toMatchObject({ alert_only: true });
  });

  it("sends detected_from/detected_to converted from Bangkok local time", async () => {
    renderPage();
    await waitFor(() => expect(mockedGetOperationalMap).toHaveBeenCalledTimes(1));

    fireEvent.change(screen.getByLabelText("ตรวจพบตั้งแต่"), { target: { value: "2026-07-29T13:00" } });
    await waitFor(() => expect(mockedGetOperationalMap).toHaveBeenCalledTimes(2));
    expect(mockedGetOperationalMap.mock.calls[1][0]).toMatchObject({ detected_from: "2026-07-29T06:00:00" });
  });

  it("blocks the request when the date range is invalid, before calling the API", async () => {
    renderPage();
    await waitFor(() => expect(mockedGetOperationalMap).toHaveBeenCalledTimes(1));

    fireEvent.change(screen.getByLabelText("ตรวจพบตั้งแต่"), { target: { value: "2026-07-29T13:00" } });
    await waitFor(() => expect(mockedGetOperationalMap).toHaveBeenCalledTimes(2));
    fireEvent.change(screen.getByLabelText("ถึง"), { target: { value: "2026-07-29T06:00" } });

    await waitFor(() => expect(screen.getByRole("alert")).toHaveTextContent("ช่วงเวลาที่เลือกไม่ถูกต้อง"));
    // Still only 2 calls -- the invalid range never triggers a 3rd request.
    expect(mockedGetOperationalMap).toHaveBeenCalledTimes(2);
  });

  it("reset filters clears every field and reissues the default request", async () => {
    renderPage();
    await waitFor(() => expect(mockedGetOperationalMap).toHaveBeenCalledTimes(1));

    fireEvent.change(screen.getByLabelText("ระดับความเสี่ยง"), { target: { value: "critical" } });
    await waitFor(() => expect(mockedGetOperationalMap).toHaveBeenCalledTimes(2));

    fireEvent.click(screen.getByRole("button", { name: "ล้างตัวกรอง" }));
    await waitFor(() => expect(mockedGetOperationalMap).toHaveBeenCalledTimes(3));
    expect(mockedGetOperationalMap.mock.calls[2][0]).toMatchObject({ risk_level: undefined });
    expect(screen.getByLabelText<HTMLSelectElement>("ระดับความเสี่ยง").value).toBe("");
  });
});

describe("OperationsMapPage -- refresh behavior", () => {
  it("manual refresh reissues the request", async () => {
    renderPage();
    await waitFor(() => expect(mockedGetOperationalMap).toHaveBeenCalledTimes(1));

    fireEvent.click(screen.getByRole("button", { name: /รีเฟรช/ }));
    await waitFor(() => expect(mockedGetOperationalMap).toHaveBeenCalledTimes(2));
  });

  it("a stale in-flight request never overwrites a newer filter result", async () => {
    const first = deferred<OperationalMap>();
    const second = deferred<OperationalMap>();
    let callCount = 0;
    mockedGetOperationalMap.mockImplementation((_params, signal) => {
      callCount += 1;
      const current = callCount === 1 ? first : second;
      signal?.addEventListener("abort", () => current.reject(new DOMException("Aborted", "AbortError")));
      return current.promise;
    });

    renderPage();
    await waitFor(() => expect(mockedGetOperationalMap).toHaveBeenCalledTimes(1));

    fireEvent.change(screen.getByLabelText("ระดับความเสี่ยง"), { target: { value: "critical" } });
    await waitFor(() => expect(mockedGetOperationalMap).toHaveBeenCalledTimes(2));

    second.resolve(mapResponse({ events: [event({ risk_evaluation_id: 99, hotspot_id: 99 })] }));
    await waitFor(() => expect(screen.getByText("#99")).toBeInTheDocument());

    // The first (now-aborted) request resolving afterward must not
    // clobber the newer, already-displayed result.
    first.resolve(mapResponse({ events: [event({ risk_evaluation_id: 1, hotspot_id: 1 })] }));
    await new Promise((resolve) => setTimeout(resolve, 0));
    expect(screen.getByText("#99")).toBeInTheDocument();
  });
});

describe("OperationsMapPage -- event selection and alert link", () => {
  it("clicking a marker selects the event and shows its detail", async () => {
    mockedGetOperationalMap.mockResolvedValue(mapResponse({ events: [event({ risk_evaluation_id: 3, hotspot_id: 77 })] }));
    renderPage();
    await waitFor(() => expect(screen.getByTestId("event-marker")).toBeInTheDocument());

    fireEvent.click(screen.getByTestId("event-marker"));
    // "#77" now appears twice -- once in the always-visible event list,
    // once in the newly shown detail panel.
    await waitFor(() => expect(screen.getAllByText("#77")).toHaveLength(2));
  });

  it("the event list is a keyboard-accessible alternative to marker selection", async () => {
    mockedGetOperationalMap.mockResolvedValue(mapResponse({ events: [event({ risk_evaluation_id: 3, hotspot_id: 77 })] }));
    renderPage();
    await waitFor(() => expect(screen.getByText("#77")).toBeInTheDocument());

    const listButtons = screen.getAllByRole("button", { name: /77/ });
    expect(listButtons.length).toBeGreaterThan(0);
    fireEvent.click(listButtons[0]);
    expect(listButtons[0]).toHaveAttribute("aria-pressed", "true");
  });

  it("shows the alert link only when the event has an alert", async () => {
    mockedGetOperationalMap.mockResolvedValue(
      mapResponse({ events: [event({ risk_evaluation_id: 3, alert_id: 9, alert_status: "open", alert_severity: "high" })] }),
    );
    renderPage();
    fireEvent.click(await screen.findByTestId("event-marker"));
    expect(await screen.findByRole("link", { name: "ดูรายละเอียดการแจ้งเตือน" })).toHaveAttribute("href", "/alerts/9");
  });

  it("clicking the alert link marks seen then navigates", async () => {
    mockedNotificationsApi.markFireAlertsSeen.mockResolvedValue(defaultSummary());
    mockedGetOperationalMap.mockResolvedValue(
      mapResponse({ events: [event({ risk_evaluation_id: 3, alert_id: 9, alert_status: "open", alert_severity: "high" })] }),
    );
    renderPage();
    fireEvent.click(await screen.findByTestId("event-marker"));
    fireEvent.click(await screen.findByRole("link", { name: "ดูรายละเอียดการแจ้งเตือน" }));

    await waitFor(() => expect(mockedNotificationsApi.markFireAlertsSeen).toHaveBeenCalledWith(9));
    await waitFor(() => expect(screen.getByText("รายละเอียดการแจ้งเตือน")).toBeInTheDocument());
  });

  it("navigation still occurs even when mark-seen fails", async () => {
    mockedNotificationsApi.markFireAlertsSeen.mockRejectedValue(new ApiError(503, "unavailable"));
    mockedGetOperationalMap.mockResolvedValue(
      mapResponse({ events: [event({ risk_evaluation_id: 3, alert_id: 9, alert_status: "open", alert_severity: "high" })] }),
    );
    renderPage();
    fireEvent.click(await screen.findByTestId("event-marker"));
    fireEvent.click(await screen.findByRole("link", { name: "ดูรายละเอียดการแจ้งเตือน" }));

    await waitFor(() => expect(screen.getByText("รายละเอียดการแจ้งเตือน")).toBeInTheDocument());
  });
});

describe("OperationsMapPage -- truncation / configuration errors", () => {
  it("shows a notice when the response is truncated", async () => {
    mockedGetOperationalMap.mockResolvedValue(mapResponse({ truncated: true, events: [event()] }));
    renderPage();
    await waitFor(() => expect(screen.getByText(/ยังมีเหตุการณ์อื่นที่ไม่ได้แสดง/)).toBeInTheDocument());
  });

  it("shows a notice when configuration_error_count is positive", async () => {
    mockedGetOperationalMap.mockResolvedValue(mapResponse({ configuration_error_count: 4 }));
    renderPage();
    await waitFor(() => expect(screen.getByText(/พบจุดความร้อน 4 จุด/)).toBeInTheDocument());
  });
});

describe("OperationsMapPage -- map frame", () => {
  it("renders the map inside the page-owned map frame that carries the height contract", async () => {
    renderPage();
    await waitFor(() => expect(screen.getByTestId("map-container")).toBeInTheDocument());
    const frame = screen.getByTestId("map-frame");
    expect(frame).toContainElement(screen.getByTestId("map-container"));
  });
});

describe("OperationsMapPage -- legend", () => {
  it("shows every stored risk level with a text label (not color alone)", async () => {
    renderPage();
    await waitFor(() => expect(mockedGetOperationalMap).toHaveBeenCalled());
    for (const label of ["ต่ำ", "เฝ้าระวัง", "ปานกลาง", "สูง", "วิกฤต"]) {
      expect(screen.getAllByText(label).length).toBeGreaterThan(0);
    }
  });
});
