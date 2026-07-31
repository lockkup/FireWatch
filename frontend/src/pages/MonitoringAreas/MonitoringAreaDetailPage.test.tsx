import { configure, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { MemoryRouter, Route, Routes } from "react-router-dom";
import { beforeEach, describe, expect, it, vi } from "vitest";

import * as authApi from "../../api/auth";
import type { Role } from "../../api/auth";
import { ApiError } from "../../api/client";
import * as monitoringAreasApi from "../../api/monitoringAreas";
import type { MonitoringArea } from "../../api/monitoringAreas";
import * as monitoringZonesApi from "../../api/monitoringZones";
import type { MonitoringZone } from "../../api/monitoringZones";
import { AuthProvider } from "../../auth/AuthContext";
import { MonitoringAreaDetailPage } from "./MonitoringAreaDetailPage";

vi.mock("../../api/auth");
vi.mock("../../api/monitoringAreas");
vi.mock("../../api/monitoringZones");

// See MonitoringAreaListPage.test.tsx for why this is raised here.
configure({ asyncUtilTimeout: 800 });

const mockedAuthApi = vi.mocked(authApi);
const mockedGetArea = vi.mocked(monitoringAreasApi.getMonitoringArea);
const mockedDeactivateArea = vi.mocked(monitoringAreasApi.deactivateMonitoringArea);
const mockedListZones = vi.mocked(monitoringZonesApi.listMonitoringZones);

function area(overrides: Partial<MonitoringArea> = {}): MonitoringArea {
  return {
    monitoring_area_id: 5,
    area_code: "A5",
    area_name: "พื้นที่ห้า",
    province_name: "น่าน",
    district_name: "เฉลิมพระเกียรติ",
    buffer_meter: 75,
    is_active: true,
    boundary_geojson: null,
    boundary_source: null,
    boundary_version: null,
    created_at: "2026-07-27T01:00:00",
    updated_at: "2026-07-27T01:00:00",
    ...overrides,
  };
}

function zone(overrides: Partial<MonitoringZone> = {}): MonitoringZone {
  return {
    zone_id: 9,
    monitoring_area_id: 5,
    area_type_id: 2,
    zone_name: "เขตทดสอบ",
    geometry_type: "circle",
    geometry_geojson: { type: "Point", coordinates: [101, 19] },
    geometry_version: "v1",
    center_latitude: 19,
    center_longitude: 101,
    radius_meter: 500,
    buffer_meter: null,
    risk_score_adjustment: 5,
    priority: 0,
    alert_action: null,
    is_active: true,
    created_at: "2026-07-27T01:00:00",
    updated_at: "2026-07-27T01:00:00",
    ...overrides,
  };
}

function renderDetail(role: Role = "operator") {
  mockedAuthApi.fetchCurrentUser.mockResolvedValue({ user_id: 1, username: "tester", email: null, role });
  return render(
    <MemoryRouter initialEntries={["/monitoring-areas/5"]}>
      <AuthProvider>
        <Routes>
          <Route path="/monitoring-areas" element={<div>รายการพื้นที่</div>} />
          <Route path="/monitoring-areas/:areaId" element={<MonitoringAreaDetailPage />} />
        </Routes>
      </AuthProvider>
    </MemoryRouter>,
  );
}

beforeEach(() => {
  mockedAuthApi.fetchCurrentUser.mockReset();
  mockedGetArea.mockReset();
  mockedDeactivateArea.mockReset();
  mockedListZones.mockReset().mockResolvedValue([]);
});

describe("MonitoringAreaDetailPage -- rendering", () => {
  it("shows loading then the area detail", async () => {
    mockedGetArea.mockResolvedValue(area());
    renderDetail();
    expect(screen.getByRole("status")).toBeInTheDocument();
    await waitFor(() => expect(screen.getByText("พื้นที่ห้า")).toBeInTheDocument());
    expect(screen.getByText("A5")).toBeInTheDocument();
  });

  it("shows the boundary-absent message for a null boundary_geojson", async () => {
    mockedGetArea.mockResolvedValue(area({ boundary_geojson: null }));
    renderDetail();
    await waitFor(() => expect(screen.getByText("ยังไม่มีข้อมูลขอบเขตสำหรับพื้นที่นี้")).toBeInTheDocument());
  });

  it("shows the boundary-present message when boundary_geojson exists", async () => {
    mockedGetArea.mockResolvedValue(area({ boundary_geojson: { type: "Polygon", coordinates: [] } }));
    renderDetail();
    await waitFor(() => expect(screen.getByText("มีข้อมูลขอบเขตสำหรับพื้นที่นี้แล้ว")).toBeInTheDocument());
  });

  it("shows a not-found message for a 404", async () => {
    mockedGetArea.mockRejectedValue(new ApiError(404, "Monitoring area not found."));
    renderDetail();
    await waitFor(() => expect(screen.getByText("ไม่พบพื้นที่เฝ้าระวังนี้")).toBeInTheDocument());
  });
});

describe("MonitoringAreaDetailPage -- zones list", () => {
  it("shows an empty state when the area has no zones", async () => {
    mockedGetArea.mockResolvedValue(area());
    mockedListZones.mockResolvedValue([]);
    renderDetail();
    await waitFor(() => expect(screen.getByText("ยังไม่มีเขตพื้นที่ในพื้นที่เฝ้าระวังนี้")).toBeInTheDocument());
  });

  it("renders zones scoped to this area and links to their detail pages", async () => {
    mockedGetArea.mockResolvedValue(area());
    mockedListZones.mockResolvedValue([zone()]);
    renderDetail();
    await waitFor(() => expect(screen.getByText("เขตทดสอบ")).toBeInTheDocument());
    expect(mockedListZones).toHaveBeenCalledWith(
      expect.objectContaining({ monitoring_area_id: 5 }),
      expect.anything(),
    );
    const link = screen.getByText("เขตทดสอบ").closest("a");
    expect(link).toHaveAttribute("href", "/monitoring-zones/9");
  });

  it("changing the zone status filter re-queries with the real is_active parameter", async () => {
    mockedGetArea.mockResolvedValue(area());
    mockedListZones.mockResolvedValue([zone()]);
    renderDetail();
    await waitFor(() => expect(screen.getByText("เขตทดสอบ")).toBeInTheDocument());

    fireEvent.change(screen.getByLabelText("สถานะเขตพื้นที่"), { target: { value: "inactive" } });

    await waitFor(() =>
      expect(mockedListZones).toHaveBeenLastCalledWith(
        expect.objectContaining({ monitoring_area_id: 5, is_active: false }),
        expect.anything(),
      ),
    );
  });
});

describe("MonitoringAreaDetailPage -- deactivate", () => {
  it("requires confirmation before calling the deactivate endpoint", async () => {
    mockedGetArea.mockResolvedValue(area());
    renderDetail();
    await waitFor(() => expect(screen.getByText("พื้นที่ห้า")).toBeInTheDocument());

    fireEvent.click(screen.getByRole("button", { name: "ปิดใช้งานพื้นที่นี้" }));
    expect(screen.getByRole("dialog")).toBeInTheDocument();
    expect(mockedDeactivateArea).not.toHaveBeenCalled();
  });

  it("on confirm, calls DELETE and refreshes to reflect the real is_active=false state (no local invention)", async () => {
    mockedGetArea.mockResolvedValueOnce(area({ is_active: true })).mockResolvedValueOnce(area({ is_active: false }));
    mockedDeactivateArea.mockResolvedValue(undefined);
    renderDetail();
    await waitFor(() => expect(screen.getByText("พื้นที่ห้า")).toBeInTheDocument());

    fireEvent.click(screen.getByRole("button", { name: "ปิดใช้งานพื้นที่นี้" }));
    fireEvent.click(screen.getByRole("button", { name: "ปิดใช้งาน" }));

    await waitFor(() => expect(mockedDeactivateArea).toHaveBeenCalledWith(5));
    await waitFor(() => expect(screen.getAllByText("ปิดใช้งานแล้ว").length).toBeGreaterThan(0));
    expect(screen.queryByRole("button", { name: "ปิดใช้งานพื้นที่นี้" })).not.toBeInTheDocument();
  });

  it("shows a safe error message when deactivation fails, and never hides the area (no hard delete)", async () => {
    mockedGetArea.mockResolvedValue(area());
    mockedDeactivateArea.mockRejectedValue(new ApiError(503, "Monitoring area service is temporarily unavailable."));
    renderDetail();
    await waitFor(() => expect(screen.getByText("พื้นที่ห้า")).toBeInTheDocument());

    fireEvent.click(screen.getByRole("button", { name: "ปิดใช้งานพื้นที่นี้" }));
    fireEvent.click(screen.getByRole("button", { name: "ปิดใช้งาน" }));

    await waitFor(() =>
      expect(screen.getByText("Monitoring area service is temporarily unavailable.")).toBeInTheDocument(),
    );
    expect(screen.getByText("พื้นที่ห้า")).toBeInTheDocument();
  });
});

describe("MonitoringAreaDetailPage -- role gating", () => {
  it.each(["field_officer", "viewer"] as const)(
    "role=%s never calls the API and sees a permission-denied message",
    async (role) => {
      renderDetail(role);
      await waitFor(() => expect(screen.getByText("คุณไม่มีสิทธิ์เข้าถึงหน้านี้")).toBeInTheDocument());
      expect(mockedGetArea).not.toHaveBeenCalled();
      expect(mockedListZones).not.toHaveBeenCalled();
    },
  );
});
