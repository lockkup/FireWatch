import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { MemoryRouter, Route, Routes } from "react-router-dom";
import { beforeEach, describe, expect, it, vi } from "vitest";

import * as authApi from "../../api/auth";
import { ApiError } from "../../api/client";
import * as monitoringAreasApi from "../../api/monitoringAreas";
import type { MonitoringArea } from "../../api/monitoringAreas";
import { AuthProvider } from "../../auth/AuthContext";
import type { GeometryEditorValue } from "../../components/MonitoringGeometryEditor/geometryEditorValue";
import { MonitoringAreaBoundaryEditPage } from "./MonitoringAreaBoundaryEditPage";

// The real MonitoringGeometryEditor (Leaflet.draw-based) has its own
// dedicated test file -- here it is replaced with a minimal controlled
// stub exposing a single "draw" button that hands the page a fixed
// test polygon via the same onChange contract, so this page's own
// logic (load, save, expected_boundary_version, 404/409/422/503
// handling, unsaved-change protection) can be verified without needing
// jsdom to drive real map interaction.
vi.mock("../../components/MonitoringGeometryEditor/MonitoringGeometryEditor", () => {
  return {
    MonitoringGeometryEditor: ({
      onChange,
    }: {
      onChange: (next: GeometryEditorValue) => void;
    }) => (
      <button
        type="button"
        data-testid="stub-draw-polygon"
        onClick={() =>
          onChange({
            geojson: {
              type: "Polygon",
              coordinates: [[[100, 19], [100.2, 19], [100.2, 19.2], [100, 19]]],
            } as unknown as GeometryEditorValue["geojson"],
            centerLatitude: null,
            centerLongitude: null,
            radiusMeter: null,
          })
        }
      >
        stub draw polygon
      </button>
    ),
  };
});

vi.mock("../../api/auth");
vi.mock("../../api/monitoringAreas");

const mockedAuthApi = vi.mocked(authApi);
const mockedGetArea = vi.mocked(monitoringAreasApi.getMonitoringArea);
const mockedUpdateBoundary = vi.mocked(monitoringAreasApi.updateMonitoringAreaBoundary);

function mockUser(role: "admin" | "operator" | "field_officer" | "viewer") {
  return { user_id: 1, username: "tester", email: null, role };
}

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

function renderPage(areaId = "5", role: "admin" | "operator" | "field_officer" | "viewer" = "admin") {
  mockedAuthApi.fetchCurrentUser.mockResolvedValue(mockUser(role));
  return render(
    <MemoryRouter initialEntries={[`/monitoring-areas/${areaId}/boundary/edit`]}>
      <AuthProvider>
        <Routes>
          <Route path="/monitoring-areas/:areaId/boundary/edit" element={<MonitoringAreaBoundaryEditPage />} />
          <Route path="/monitoring-areas/:areaId" element={<div>รายละเอียดพื้นที่เฝ้าระวัง</div>} />
        </Routes>
      </AuthProvider>
    </MemoryRouter>,
  );
}

beforeEach(() => {
  mockedAuthApi.fetchCurrentUser.mockReset();
  mockedGetArea.mockReset();
  mockedUpdateBoundary.mockReset();
});

describe("MonitoringAreaBoundaryEditPage -- access", () => {
  it("admin can access the boundary editor", async () => {
    mockedGetArea.mockResolvedValue(area());
    renderPage("5", "admin");
    await waitFor(() => expect(screen.getByText("วาด/แก้ไขขอบเขตพื้นที่")).toBeInTheDocument());
  });

  it("operator can access the boundary editor", async () => {
    mockedGetArea.mockResolvedValue(area());
    renderPage("5", "operator");
    await waitFor(() => expect(screen.getByText("วาด/แก้ไขขอบเขตพื้นที่")).toBeInTheDocument());
  });

  it("field_officer is denied", async () => {
    renderPage("5", "field_officer");
    await waitFor(() => expect(screen.getByText("คุณไม่มีสิทธิ์เข้าถึงหน้านี้")).toBeInTheDocument());
    expect(mockedGetArea).not.toHaveBeenCalled();
  });

  it("viewer is denied", async () => {
    renderPage("5", "viewer");
    await waitFor(() => expect(screen.getByText("คุณไม่มีสิทธิ์เข้าถึงหน้านี้")).toBeInTheDocument());
  });
});

describe("MonitoringAreaBoundaryEditPage -- load states", () => {
  it("shows a loading state while the request is pending", async () => {
    mockedGetArea.mockReturnValue(new Promise(() => undefined));
    renderPage();
    await waitFor(() => expect(screen.getByText("กำลังโหลดข้อมูล…")).toBeInTheDocument());
  });

  it("shows a safe 404 state for a missing area", async () => {
    mockedGetArea.mockRejectedValue(new ApiError(404, "not found"));
    renderPage();
    await waitFor(() => expect(screen.getByText("ไม่พบพื้นที่เฝ้าระวังนี้")).toBeInTheDocument());
  });

  it("shows the existing boundary status when one is already present", async () => {
    mockedGetArea.mockResolvedValue(
      area({ boundary_geojson: { type: "Polygon", coordinates: [] }, boundary_source: "import_v1", boundary_version: "a".repeat(64) }),
    );
    renderPage();
    await waitFor(() => expect(screen.getByText(/มีข้อมูลขอบเขตสำหรับพื้นที่นี้แล้ว/)).toBeInTheDocument());
  });
});

describe("MonitoringAreaBoundaryEditPage -- draft and save", () => {
  it("disables Save until a complete draft exists", async () => {
    mockedGetArea.mockResolvedValue(area());
    renderPage();
    await waitFor(() => expect(screen.getByText("บันทึกขอบเขต")).toBeInTheDocument());
    expect(screen.getByText("บันทึกขอบเขต")).toBeDisabled();
  });

  it("enables Save once a polygon is drawn, and sends expected_boundary_version", async () => {
    mockedGetArea.mockResolvedValue(area({ boundary_version: null }));
    mockedUpdateBoundary.mockResolvedValue(
      area({ boundary_geojson: { type: "Polygon", coordinates: [] }, boundary_source: "interactive_editor", boundary_version: "b".repeat(64) }),
    );
    renderPage();
    await waitFor(() => expect(screen.getByTestId("stub-draw-polygon")).toBeInTheDocument());

    fireEvent.click(screen.getByTestId("stub-draw-polygon"));
    expect(screen.getByText("บันทึกขอบเขต")).not.toBeDisabled();

    fireEvent.click(screen.getByText("บันทึกขอบเขต"));

    await waitFor(() => expect(mockedUpdateBoundary).toHaveBeenCalledTimes(1));
    expect(mockedUpdateBoundary).toHaveBeenCalledWith(
      5,
      expect.objectContaining({ expected_boundary_version: null }),
    );
  });

  it("shows a concise success state after a successful save", async () => {
    mockedGetArea.mockResolvedValue(area());
    mockedUpdateBoundary.mockResolvedValue(
      area({ boundary_geojson: { type: "Polygon", coordinates: [] }, boundary_version: "c".repeat(64) }),
    );
    renderPage();
    await waitFor(() => expect(screen.getByTestId("stub-draw-polygon")).toBeInTheDocument());
    fireEvent.click(screen.getByTestId("stub-draw-polygon"));
    fireEvent.click(screen.getByText("บันทึกขอบเขต"));

    await waitFor(() => expect(screen.getByText("บันทึกขอบเขตพื้นที่เรียบร้อยแล้ว")).toBeInTheDocument());
  });

  it("shows a safe 409 state on a stale boundary version", async () => {
    mockedGetArea.mockResolvedValue(area());
    mockedUpdateBoundary.mockRejectedValue(new ApiError(409, "conflict"));
    renderPage();
    await waitFor(() => expect(screen.getByTestId("stub-draw-polygon")).toBeInTheDocument());
    fireEvent.click(screen.getByTestId("stub-draw-polygon"));
    fireEvent.click(screen.getByText("บันทึกขอบเขต"));

    await waitFor(() => expect(screen.getByText(/ถูกแก้ไขโดยผู้อื่นแล้ว/)).toBeInTheDocument());
  });

  it("shows a safe 422 state on invalid geometry", async () => {
    mockedGetArea.mockResolvedValue(area());
    mockedUpdateBoundary.mockRejectedValue(new ApiError(422, "invalid"));
    renderPage();
    await waitFor(() => expect(screen.getByTestId("stub-draw-polygon")).toBeInTheDocument());
    fireEvent.click(screen.getByTestId("stub-draw-polygon"));
    fireEvent.click(screen.getByText("บันทึกขอบเขต"));

    await waitFor(() => expect(screen.getByText(/รูปทรงขอบเขตที่วาดไม่ถูกต้อง/)).toBeInTheDocument());
  });

  it("shows a safe 503 state on persistence failure", async () => {
    mockedGetArea.mockResolvedValue(area());
    mockedUpdateBoundary.mockRejectedValue(new ApiError(503, "unavailable"));
    renderPage();
    await waitFor(() => expect(screen.getByTestId("stub-draw-polygon")).toBeInTheDocument());
    fireEvent.click(screen.getByTestId("stub-draw-polygon"));
    fireEvent.click(screen.getByText("บันทึกขอบเขต"));

    await waitFor(() => expect(screen.getByText(/ไม่สามารถบันทึกขอบเขตพื้นที่ได้ในขณะนี้/)).toBeInTheDocument());
  });

  it("shows unsaved-change protection while a draft differs from the last saved value", async () => {
    mockedGetArea.mockResolvedValue(area());
    renderPage();
    await waitFor(() => expect(screen.getByTestId("stub-draw-polygon")).toBeInTheDocument());

    fireEvent.click(screen.getByTestId("stub-draw-polygon"));

    expect(screen.getByText("มีการเปลี่ยนแปลงที่ยังไม่ได้บันทึก")).toBeInTheDocument();
  });

  it("restoring the last saved value clears the unsaved-change notice", async () => {
    mockedGetArea.mockResolvedValue(area());
    renderPage();
    await waitFor(() => expect(screen.getByTestId("stub-draw-polygon")).toBeInTheDocument());

    fireEvent.click(screen.getByTestId("stub-draw-polygon"));
    fireEvent.click(screen.getByText("คืนค่าล่าสุดที่บันทึกไว้"));

    expect(screen.queryByText("มีการเปลี่ยนแปลงที่ยังไม่ได้บันทึก")).not.toBeInTheDocument();
  });
});
