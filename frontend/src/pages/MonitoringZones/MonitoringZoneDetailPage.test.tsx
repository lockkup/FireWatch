import { configure, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { MemoryRouter, Route, Routes } from "react-router-dom";
import { beforeEach, describe, expect, it, vi } from "vitest";

import * as areaTypesApi from "../../api/areaTypes";
import type { AreaType } from "../../api/areaTypes";
import * as authApi from "../../api/auth";
import type { Role } from "../../api/auth";
import { ApiError } from "../../api/client";
import * as monitoringZonesApi from "../../api/monitoringZones";
import type { MonitoringZone } from "../../api/monitoringZones";
import { AuthProvider } from "../../auth/AuthContext";
import { MonitoringZoneDetailPage } from "./MonitoringZoneDetailPage";

vi.mock("../../api/auth");
vi.mock("../../api/monitoringZones");
vi.mock("../../api/areaTypes");
// The geometry preview embeds real Leaflet/react-leaflet map rendering --
// out of scope for this page's own tests (its own component test covers
// preview behavior). Mocking it here keeps this suite fast and focused,
// matching the project's existing convention of mocking heavy map/preview
// components in page-level tests.
vi.mock("../../components/MonitoringGeometryPreview/MonitoringGeometryPreview", () => ({
  MonitoringGeometryPreview: () => <div data-testid="geometry-preview-stub" />,
}));

// See MonitoringAreas/MonitoringAreaListPage.test.tsx for why this is raised here.
configure({ asyncUtilTimeout: 800 });

const mockedAuthApi = vi.mocked(authApi);
const mockedGetZone = vi.mocked(monitoringZonesApi.getMonitoringZone);
const mockedDeactivateZone = vi.mocked(monitoringZonesApi.deactivateMonitoringZone);
const mockedListAreaTypes = vi.mocked(areaTypesApi.listAreaTypes);

function areaType(overrides: Partial<AreaType> = {}): AreaType {
  return {
    area_type_id: 2,
    type_code: "FOREST",
    type_name: "พื้นที่ป่า",
    description: null,
    map_color: null,
    default_risk_score: 3,
    default_alert_action: null,
    is_active: true,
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
    priority: 2,
    alert_action: "แจ้งเตือนหน่วยลาดตระเวน",
    is_active: true,
    created_at: "2026-07-27T01:00:00",
    updated_at: "2026-07-27T01:00:00",
    ...overrides,
  };
}

function renderDetail(role: Role = "operator") {
  mockedAuthApi.fetchCurrentUser.mockResolvedValue({ user_id: 1, username: "tester", email: null, role });
  return render(
    <MemoryRouter initialEntries={["/monitoring-zones/9"]}>
      <AuthProvider>
        <Routes>
          <Route path="/monitoring-areas/:areaId" element={<div>รายละเอียดพื้นที่</div>} />
          <Route path="/monitoring-zones/:zoneId" element={<MonitoringZoneDetailPage />} />
        </Routes>
      </AuthProvider>
    </MemoryRouter>,
  );
}

beforeEach(() => {
  mockedAuthApi.fetchCurrentUser.mockReset();
  mockedGetZone.mockReset();
  mockedDeactivateZone.mockReset();
  mockedListAreaTypes.mockReset();
  mockedListAreaTypes.mockResolvedValue([areaType()]);
});

describe("MonitoringZoneDetailPage -- rendering", () => {
  it("shows loading then the zone detail, including only committed fields", async () => {
    mockedGetZone.mockResolvedValue(zone());
    renderDetail();
    expect(screen.getByRole("status")).toBeInTheDocument();
    await waitFor(() => expect(screen.getByText("เขตทดสอบ")).toBeInTheDocument());
    expect(screen.getByText("500")).toBeInTheDocument();
    expect(screen.getByText("5")).toBeInTheDocument();
    expect(screen.getByText("แจ้งเตือนหน่วยลาดตระเวน")).toBeInTheDocument();
    expect(screen.getByTestId("geometry-preview-stub")).toBeInTheDocument();
  });

  it("never invents a Point geometry-type label -- shows the exact committed type", async () => {
    mockedGetZone.mockResolvedValue(zone({ geometry_type: "polygon", radius_meter: null }));
    renderDetail();
    await waitFor(() => expect(screen.getByText(/Polygon/)).toBeInTheDocument());
  });

  it("shows a not-found message for a 404", async () => {
    mockedGetZone.mockRejectedValue(new ApiError(404, "Monitoring zone not found."));
    renderDetail();
    await waitFor(() => expect(screen.getByText("ไม่พบเขตพื้นที่นี้")).toBeInTheDocument());
  });
});

describe("MonitoringZoneDetailPage -- area-type label resolution", () => {
  it("resolves the real area-type name and code instead of only the numeric id", async () => {
    mockedGetZone.mockResolvedValue(zone({ area_type_id: 2 }));
    mockedListAreaTypes.mockResolvedValue([areaType({ area_type_id: 2, type_name: "พื้นที่ป่า", type_code: "FOREST" })]);
    renderDetail();
    await waitFor(() => expect(screen.getByText("พื้นที่ป่า (FOREST)")).toBeInTheDocument());
    expect(screen.queryByText("#2")).not.toBeInTheDocument();
  });

  it("issues exactly one area-type request regardless of how many zone fields are rendered", async () => {
    mockedGetZone.mockResolvedValue(zone({ area_type_id: 2 }));
    mockedListAreaTypes.mockResolvedValue([areaType({ area_type_id: 2 })]);
    renderDetail();
    await waitFor(() => expect(screen.getByText("พื้นที่ป่า (FOREST)")).toBeInTheDocument());
    expect(mockedListAreaTypes).toHaveBeenCalledTimes(1);
  });

  it("shows the committed inactive status when the area type is deactivated", async () => {
    mockedGetZone.mockResolvedValue(zone({ area_type_id: 2 }));
    mockedListAreaTypes.mockResolvedValue([areaType({ area_type_id: 2, is_active: false })]);
    renderDetail();
    await waitFor(() => expect(screen.getByText(/พื้นที่ป่า \(FOREST\) \(ปิดใช้งานแล้ว\)/)).toBeInTheDocument());
  });

  it("shows a safe fallback when the area type is missing from the list", async () => {
    mockedGetZone.mockResolvedValue(zone({ area_type_id: 999 }));
    mockedListAreaTypes.mockResolvedValue([areaType({ area_type_id: 2 })]);
    renderDetail();
    await waitFor(() => expect(screen.getByText(/ไม่พบข้อมูลประเภทพื้นที่/)).toBeInTheDocument());
    expect(screen.getByText(/#999/)).toBeInTheDocument();
  });

  it("shows a safe fallback when the area-type request fails, while the zone detail stays usable", async () => {
    mockedGetZone.mockResolvedValue(zone({ area_type_id: 2 }));
    mockedListAreaTypes.mockRejectedValue(new ApiError(503, "Area type service is temporarily unavailable."));
    renderDetail();
    await waitFor(() => expect(screen.getByText("เขตทดสอบ")).toBeInTheDocument());
    await waitFor(() => expect(screen.getByText(/ไม่สามารถโหลดข้อมูลประเภทพื้นที่ได้/)).toBeInTheDocument());
    // The rest of the zone detail (name, geometry) must still render.
    expect(screen.getByTestId("geometry-preview-stub")).toBeInTheDocument();
  });

  it("never leaks a raw ApiError message into the area-type fallback text", async () => {
    mockedGetZone.mockResolvedValue(zone({ area_type_id: 2 }));
    mockedListAreaTypes.mockRejectedValue(new ApiError(403, "Forbidden -- internal detail"));
    renderDetail();
    await waitFor(() => expect(screen.getByText(/ไม่สามารถโหลดข้อมูลประเภทพื้นที่ได้/)).toBeInTheDocument());
    expect(screen.queryByText(/internal detail/)).not.toBeInTheDocument();
  });
});

describe("MonitoringZoneDetailPage -- deactivate", () => {
  it("requires confirmation before calling deactivate", async () => {
    mockedGetZone.mockResolvedValue(zone());
    renderDetail();
    await waitFor(() => expect(screen.getByText("เขตทดสอบ")).toBeInTheDocument());

    fireEvent.click(screen.getByRole("button", { name: "ปิดใช้งานเขตพื้นที่นี้" }));
    expect(screen.getByRole("dialog")).toBeInTheDocument();
    expect(mockedDeactivateZone).not.toHaveBeenCalled();
  });

  it("on confirm, calls DELETE and reflects the server-confirmed is_active=false", async () => {
    mockedGetZone.mockResolvedValueOnce(zone({ is_active: true })).mockResolvedValueOnce(zone({ is_active: false }));
    mockedDeactivateZone.mockResolvedValue(undefined);
    renderDetail();
    await waitFor(() => expect(screen.getByText("เขตทดสอบ")).toBeInTheDocument());

    fireEvent.click(screen.getByRole("button", { name: "ปิดใช้งานเขตพื้นที่นี้" }));
    fireEvent.click(screen.getByRole("button", { name: "ปิดใช้งาน" }));

    await waitFor(() => expect(mockedDeactivateZone).toHaveBeenCalledWith(9));
    await waitFor(() => expect(screen.getByText("ปิดใช้งานแล้ว")).toBeInTheDocument());
    expect(screen.queryByRole("button", { name: "ปิดใช้งานเขตพื้นที่นี้" })).not.toBeInTheDocument();
  });

  it("shows a safe error message when deactivation fails", async () => {
    mockedGetZone.mockResolvedValue(zone());
    mockedDeactivateZone.mockRejectedValue(new ApiError(503, "Monitoring zone service is temporarily unavailable."));
    renderDetail();
    await waitFor(() => expect(screen.getByText("เขตทดสอบ")).toBeInTheDocument());

    fireEvent.click(screen.getByRole("button", { name: "ปิดใช้งานเขตพื้นที่นี้" }));
    fireEvent.click(screen.getByRole("button", { name: "ปิดใช้งาน" }));

    await waitFor(() =>
      expect(screen.getByText("Monitoring zone service is temporarily unavailable.")).toBeInTheDocument(),
    );
  });
});

describe("MonitoringZoneDetailPage -- role gating", () => {
  it.each(["field_officer", "viewer"] as const)(
    "role=%s never calls the API and sees a permission-denied message",
    async (role) => {
      renderDetail(role);
      await waitFor(() => expect(screen.getByText("คุณไม่มีสิทธิ์เข้าถึงหน้านี้")).toBeInTheDocument());
      expect(mockedGetZone).not.toHaveBeenCalled();
      expect(mockedListAreaTypes).not.toHaveBeenCalled();
    },
  );
});
