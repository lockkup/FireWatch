import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { MemoryRouter, Route, Routes } from "react-router-dom";
import { beforeEach, describe, expect, it, vi } from "vitest";

import * as authApi from "../../api/auth";
import { ApiError } from "../../api/client";
import * as monitoringAreasApi from "../../api/monitoringAreas";
import type { MonitoringArea } from "../../api/monitoringAreas";
import { AuthProvider } from "../../auth/AuthContext";
import type {
  GeometryEditorInteractionState,
  GeometryEditorValue,
} from "../../components/MonitoringGeometryEditor/geometryEditorValue";
import { MonitoringAreaBoundaryEditPage } from "./MonitoringAreaBoundaryEditPage";

const DRAWN_POLYGON = {
  type: "Polygon",
  coordinates: [[[100, 19], [100.2, 19], [100.2, 19.2], [100, 19]]],
} as unknown as GeometryEditorValue["geojson"];

const EDITED_POLYGON = {
  type: "Polygon",
  coordinates: [[[105, 20], [105.2, 20], [105.2, 20.2], [105, 20]]],
} as unknown as GeometryEditorValue["geojson"];

// The real MonitoringGeometryEditor (Leaflet.draw-based) has its own
// dedicated test file -- here it is replaced with a minimal controlled
// stub exposing fixed buttons that drive the page through the same
// onChange/onInteractionChange contract the real editor uses, so this
// page's own logic (load, save, expected_boundary_version, 404/409/422/
// 503 handling, unsaved-change protection, and Phase 6.1E-R3F2's
// interaction-state gating) can be verified without needing jsdom to
// drive real map interaction.
//
// - stub-draw-polygon: a confirmed geometry change with no preceding
//   interaction (mirrors how existing save/error tests already drove
//   this page before Phase 6.1E-R3F2).
// - stub-start-editing: reports "editing" only, geometry unchanged --
//   an unconfirmed Leaflet gesture in progress.
// - stub-confirm-edit: reports the edited geometry and returns to
//   "idle" -- mirrors a real draw:edited followed by draw:editstop.
// - stub-cancel-edit: returns to "idle" with no geometry change --
//   mirrors Leaflet's own edit-toolbar Cancel action.
vi.mock("../../components/MonitoringGeometryEditor/MonitoringGeometryEditor", () => {
  return {
    MonitoringGeometryEditor: ({
      onChange,
      onInteractionChange,
    }: {
      onChange: (next: GeometryEditorValue) => void;
      onInteractionChange?: (state: GeometryEditorInteractionState) => void;
    }) => (
      <div>
        <button
          type="button"
          data-testid="stub-draw-polygon"
          onClick={() =>
            onChange({ geojson: DRAWN_POLYGON, centerLatitude: null, centerLongitude: null, radiusMeter: null })
          }
        >
          stub draw polygon
        </button>
        <button type="button" data-testid="stub-start-editing" onClick={() => onInteractionChange?.("editing")}>
          stub start editing
        </button>
        <button
          type="button"
          data-testid="stub-confirm-edit"
          onClick={() => {
            onChange({ geojson: EDITED_POLYGON, centerLatitude: null, centerLongitude: null, radiusMeter: null });
            onInteractionChange?.("idle");
          }}
        >
          stub confirm edit
        </button>
        <button type="button" data-testid="stub-cancel-edit" onClick={() => onInteractionChange?.("idle")}>
          stub cancel edit
        </button>
      </div>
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
    await waitFor(() => expect(screen.getByText("บันทึกลงระบบ")).toBeInTheDocument());
    expect(screen.getByText("บันทึกลงระบบ")).toBeDisabled();
  });

  it("disables Save for a clean persisted boundary (no unsaved change)", async () => {
    mockedGetArea.mockResolvedValue(
      area({ boundary_geojson: { type: "Polygon", coordinates: [] }, boundary_version: "a".repeat(64) }),
    );
    renderPage();
    await waitFor(() => expect(screen.getByText("บันทึกลงระบบ")).toBeInTheDocument());
    expect(screen.getByText("บันทึกลงระบบ")).toBeDisabled();
  });

  it("enables Save once a polygon is drawn, and sends expected_boundary_version", async () => {
    mockedGetArea.mockResolvedValue(area({ boundary_version: null }));
    mockedUpdateBoundary.mockResolvedValue(
      area({ boundary_geojson: { type: "Polygon", coordinates: [] }, boundary_source: "interactive_editor", boundary_version: "b".repeat(64) }),
    );
    renderPage();
    await waitFor(() => expect(screen.getByTestId("stub-draw-polygon")).toBeInTheDocument());

    fireEvent.click(screen.getByTestId("stub-draw-polygon"));
    expect(screen.getByText("บันทึกลงระบบ")).not.toBeDisabled();

    fireEvent.click(screen.getByText("บันทึกลงระบบ"));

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
    fireEvent.click(screen.getByText("บันทึกลงระบบ"));

    await waitFor(() => expect(screen.getByText("บันทึกขอบเขตพื้นที่เรียบร้อยแล้ว")).toBeInTheDocument());
  });

  it("shows a safe 409 state on a stale boundary version", async () => {
    mockedGetArea.mockResolvedValue(area());
    mockedUpdateBoundary.mockRejectedValue(new ApiError(409, "conflict"));
    renderPage();
    await waitFor(() => expect(screen.getByTestId("stub-draw-polygon")).toBeInTheDocument());
    fireEvent.click(screen.getByTestId("stub-draw-polygon"));
    fireEvent.click(screen.getByText("บันทึกลงระบบ"));

    await waitFor(() => expect(screen.getByText(/ถูกแก้ไขโดยผู้อื่นแล้ว/)).toBeInTheDocument());
  });

  it("shows a safe 422 state on invalid geometry", async () => {
    mockedGetArea.mockResolvedValue(area());
    mockedUpdateBoundary.mockRejectedValue(new ApiError(422, "invalid"));
    renderPage();
    await waitFor(() => expect(screen.getByTestId("stub-draw-polygon")).toBeInTheDocument());
    fireEvent.click(screen.getByTestId("stub-draw-polygon"));
    fireEvent.click(screen.getByText("บันทึกลงระบบ"));

    await waitFor(() => expect(screen.getByText(/รูปทรงขอบเขตที่วาดไม่ถูกต้อง/)).toBeInTheDocument());
  });

  it("shows a safe 503 state on persistence failure", async () => {
    mockedGetArea.mockResolvedValue(area());
    mockedUpdateBoundary.mockRejectedValue(new ApiError(503, "unavailable"));
    renderPage();
    await waitFor(() => expect(screen.getByTestId("stub-draw-polygon")).toBeInTheDocument());
    fireEvent.click(screen.getByTestId("stub-draw-polygon"));
    fireEvent.click(screen.getByText("บันทึกลงระบบ"));

    await waitFor(() => expect(screen.getByText(/ไม่สามารถบันทึกขอบเขตพื้นที่ได้ในขณะนี้/)).toBeInTheDocument());
  });

  it("shows unsaved-change protection while a draft differs from the last saved value", async () => {
    mockedGetArea.mockResolvedValue(area());
    renderPage();
    await waitFor(() => expect(screen.getByTestId("stub-draw-polygon")).toBeInTheDocument());

    fireEvent.click(screen.getByTestId("stub-draw-polygon"));

    expect(screen.getByText("มีการแก้ไขที่ยังไม่ได้บันทึกลงระบบ")).toBeInTheDocument();
  });

  it("restoring the last saved value clears the unsaved-change notice", async () => {
    mockedGetArea.mockResolvedValue(area());
    renderPage();
    await waitFor(() => expect(screen.getByTestId("stub-draw-polygon")).toBeInTheDocument());

    fireEvent.click(screen.getByTestId("stub-draw-polygon"));
    fireEvent.click(screen.getByText("คืนค่าล่าสุดที่บันทึกไว้"));

    expect(screen.queryByText("มีการแก้ไขที่ยังไม่ได้บันทึกลงระบบ")).not.toBeInTheDocument();
  });
});

describe("MonitoringAreaBoundaryEditPage -- interaction-state save/reset gating (Phase 6.1E-R3F2)", () => {
  it("disables Save while an interaction is active", async () => {
    mockedGetArea.mockResolvedValue(area());
    renderPage();
    await waitFor(() => expect(screen.getByTestId("stub-start-editing")).toBeInTheDocument());

    fireEvent.click(screen.getByTestId("stub-start-editing"));

    expect(screen.getByText("บันทึกลงระบบ")).toBeDisabled();
  });

  it("disables Reset while an interaction is active, even with a dirty draft", async () => {
    mockedGetArea.mockResolvedValue(area());
    renderPage();
    await waitFor(() => expect(screen.getByTestId("stub-draw-polygon")).toBeInTheDocument());
    fireEvent.click(screen.getByTestId("stub-draw-polygon"));
    expect(screen.getByText("คืนค่าล่าสุดที่บันทึกไว้")).not.toBeDisabled();

    fireEvent.click(screen.getByTestId("stub-start-editing"));

    expect(screen.getByText("คืนค่าล่าสุดที่บันทึกไว้")).toBeDisabled();
  });

  it("shows the active-interaction instruction as an aria-live status while interacting", async () => {
    mockedGetArea.mockResolvedValue(area());
    renderPage();
    await waitFor(() => expect(screen.getByTestId("stub-start-editing")).toBeInTheDocument());

    fireEvent.click(screen.getByTestId("stub-start-editing"));

    const notice = screen.getByText("กำลังแก้ไขรูปทรง กรุณากด ‘ยืนยันการแก้ไข’ บนแผนที่ก่อน");
    expect(notice).toBeInTheDocument();
    expect(notice).toHaveAttribute("aria-live", "polite");
  });

  it("sends no PUT when attempting to save during active interaction", async () => {
    mockedGetArea.mockResolvedValue(area());
    renderPage();
    await waitFor(() => expect(screen.getByTestId("stub-start-editing")).toBeInTheDocument());
    fireEvent.click(screen.getByTestId("stub-start-editing"));

    fireEvent.click(screen.getByText("บันทึกลงระบบ"));

    expect(mockedUpdateBoundary).not.toHaveBeenCalled();
  });

  it("produces a confirmed dirty draft (with aria-live warning) after Leaflet edit confirmation", async () => {
    mockedGetArea.mockResolvedValue(area());
    renderPage();
    await waitFor(() => expect(screen.getByTestId("stub-start-editing")).toBeInTheDocument());
    fireEvent.click(screen.getByTestId("stub-start-editing"));

    fireEvent.click(screen.getByTestId("stub-confirm-edit"));

    const notice = screen.getByText("มีการแก้ไขที่ยังไม่ได้บันทึกลงระบบ");
    expect(notice).toBeInTheDocument();
    expect(notice).toHaveAttribute("aria-live", "polite");
  });

  it("enables Save only after edit confirmation, not while still interacting", async () => {
    mockedGetArea.mockResolvedValue(area());
    renderPage();
    await waitFor(() => expect(screen.getByTestId("stub-start-editing")).toBeInTheDocument());
    fireEvent.click(screen.getByTestId("stub-start-editing"));
    expect(screen.getByText("บันทึกลงระบบ")).toBeDisabled();

    fireEvent.click(screen.getByTestId("stub-confirm-edit"));

    expect(screen.getByText("บันทึกลงระบบ")).not.toBeDisabled();
  });

  it("does not mark a clean page dirty when a Leaflet edit is cancelled", async () => {
    mockedGetArea.mockResolvedValue(area());
    renderPage();
    await waitFor(() => expect(screen.getByTestId("stub-start-editing")).toBeInTheDocument());
    fireEvent.click(screen.getByTestId("stub-start-editing"));

    fireEvent.click(screen.getByTestId("stub-cancel-edit"));

    expect(screen.queryByText("มีการแก้ไขที่ยังไม่ได้บันทึกลงระบบ")).not.toBeInTheDocument();
    expect(screen.getByText("บันทึกลงระบบ")).toBeDisabled();
  });
});

describe("MonitoringAreaBoundaryEditPage -- save lifecycle (Phase 6.1E-R3F2)", () => {
  it("sends exactly one PUT for a confirmed dirty draft", async () => {
    mockedGetArea.mockResolvedValue(area());
    mockedUpdateBoundary.mockResolvedValue(
      area({ boundary_geojson: { type: "Polygon", coordinates: [] }, boundary_version: "d".repeat(64) }),
    );
    renderPage();
    await waitFor(() => expect(screen.getByTestId("stub-draw-polygon")).toBeInTheDocument());
    fireEvent.click(screen.getByTestId("stub-draw-polygon"));

    fireEvent.click(screen.getByText("บันทึกลงระบบ"));

    await waitFor(() => expect(mockedUpdateBoundary).toHaveBeenCalledTimes(1));
  });

  it("prevents a duplicate PUT from a second click while saving is in flight", async () => {
    mockedGetArea.mockResolvedValue(area());
    let resolveSave: (value: MonitoringArea) => void = () => undefined;
    mockedUpdateBoundary.mockReturnValue(
      new Promise((resolve) => {
        resolveSave = resolve;
      }),
    );
    renderPage();
    await waitFor(() => expect(screen.getByTestId("stub-draw-polygon")).toBeInTheDocument());
    fireEvent.click(screen.getByTestId("stub-draw-polygon"));

    fireEvent.click(screen.getByText("บันทึกลงระบบ"));
    expect(screen.getByText("กำลังบันทึก…")).toBeDisabled();
    fireEvent.click(screen.getByText("กำลังบันทึก…"));

    expect(mockedUpdateBoundary).toHaveBeenCalledTimes(1);
    resolveSave(area({ boundary_geojson: { type: "Polygon", coordinates: [] }, boundary_version: "e".repeat(64) }));
    await waitFor(() => expect(screen.getByText("บันทึกขอบเขตพื้นที่เรียบร้อยแล้ว")).toBeInTheDocument());
  });

  it("returns to a clean, disabled state after a successful save", async () => {
    mockedGetArea.mockResolvedValue(area());
    mockedUpdateBoundary.mockResolvedValue(
      area({ boundary_geojson: { type: "Polygon", coordinates: [] }, boundary_version: "f".repeat(64) }),
    );
    renderPage();
    await waitFor(() => expect(screen.getByTestId("stub-draw-polygon")).toBeInTheDocument());
    fireEvent.click(screen.getByTestId("stub-draw-polygon"));
    fireEvent.click(screen.getByText("บันทึกลงระบบ"));

    await waitFor(() => expect(screen.getByText("บันทึกขอบเขตพื้นที่เรียบร้อยแล้ว")).toBeInTheDocument());
    expect(screen.getByText("บันทึกลงระบบ")).toBeDisabled();
    expect(screen.getByText("คืนค่าล่าสุดที่บันทึกไว้")).toBeDisabled();
  });

  it("preserves the dirty draft and re-enables Save after a failed save", async () => {
    mockedGetArea.mockResolvedValue(area());
    mockedUpdateBoundary.mockRejectedValue(new ApiError(503, "unavailable"));
    renderPage();
    await waitFor(() => expect(screen.getByTestId("stub-draw-polygon")).toBeInTheDocument());
    fireEvent.click(screen.getByTestId("stub-draw-polygon"));
    fireEvent.click(screen.getByText("บันทึกลงระบบ"));

    await waitFor(() => expect(screen.getByText(/ไม่สามารถบันทึกขอบเขตพื้นที่ได้ในขณะนี้/)).toBeInTheDocument());
    expect(screen.getByText("มีการแก้ไขที่ยังไม่ได้บันทึกลงระบบ")).toBeInTheDocument();
    expect(screen.getByText("บันทึกลงระบบ")).not.toBeDisabled();
  });
});

describe("MonitoringAreaBoundaryEditPage -- in-app navigation warning (Phase 6.1E-R3F2)", () => {
  it("warns before navigating away while an interaction is active, and blocks navigation when declined", async () => {
    mockedGetArea.mockResolvedValue(area());
    const confirmSpy = vi.spyOn(window, "confirm").mockReturnValue(false);
    renderPage();
    await waitFor(() => expect(screen.getByTestId("stub-start-editing")).toBeInTheDocument());
    fireEvent.click(screen.getByTestId("stub-start-editing"));

    fireEvent.click(screen.getByText("ยกเลิก / กลับ"));

    expect(confirmSpy).toHaveBeenCalledWith("กำลังแก้ไขรูปทรงอยู่และยังไม่ได้ยืนยัน ต้องการออกจากหน้านี้หรือไม่?");
    expect(screen.queryByText("รายละเอียดพื้นที่เฝ้าระวัง")).not.toBeInTheDocument();
    confirmSpy.mockRestore();
  });

  it("warns before navigating away with a confirmed dirty draft, and navigates when confirmed", async () => {
    mockedGetArea.mockResolvedValue(area());
    const confirmSpy = vi.spyOn(window, "confirm").mockReturnValue(true);
    renderPage();
    await waitFor(() => expect(screen.getByTestId("stub-draw-polygon")).toBeInTheDocument());
    fireEvent.click(screen.getByTestId("stub-draw-polygon"));

    fireEvent.click(screen.getByText("ยกเลิก / กลับ"));

    expect(confirmSpy).toHaveBeenCalledWith("มีการเปลี่ยนแปลงที่ยังไม่ได้บันทึกลงระบบ ต้องการออกจากหน้านี้หรือไม่?");
    await waitFor(() => expect(screen.getByText("รายละเอียดพื้นที่เฝ้าระวัง")).toBeInTheDocument());
    confirmSpy.mockRestore();
  });

  it("does not warn before navigating away from a clean state", async () => {
    mockedGetArea.mockResolvedValue(area());
    const confirmSpy = vi.spyOn(window, "confirm");
    renderPage();
    await waitFor(() => expect(screen.getByText("ยกเลิก / กลับ")).toBeInTheDocument());

    fireEvent.click(screen.getByText("ยกเลิก / กลับ"));

    expect(confirmSpy).not.toHaveBeenCalled();
    await waitFor(() => expect(screen.getByText("รายละเอียดพื้นที่เฝ้าระวัง")).toBeInTheDocument());
    confirmSpy.mockRestore();
  });
});

describe("MonitoringAreaBoundaryEditPage -- unsaved-navigation on page unload (Phase 6.1E-R3F2)", () => {
  it("warns on page unload while an interaction is active", async () => {
    mockedGetArea.mockResolvedValue(area());
    renderPage();
    await waitFor(() => expect(screen.getByTestId("stub-start-editing")).toBeInTheDocument());
    fireEvent.click(screen.getByTestId("stub-start-editing"));

    const event = new Event("beforeunload", { cancelable: true }) as BeforeUnloadEvent;
    window.dispatchEvent(event);

    expect(event.defaultPrevented).toBe(true);
  });

  it("warns on page unload with a confirmed dirty draft", async () => {
    mockedGetArea.mockResolvedValue(area());
    renderPage();
    await waitFor(() => expect(screen.getByTestId("stub-draw-polygon")).toBeInTheDocument());
    fireEvent.click(screen.getByTestId("stub-draw-polygon"));

    const event = new Event("beforeunload", { cancelable: true }) as BeforeUnloadEvent;
    window.dispatchEvent(event);

    expect(event.defaultPrevented).toBe(true);
  });

  it("does not warn on page unload from a clean state", async () => {
    mockedGetArea.mockResolvedValue(area());
    renderPage();
    await waitFor(() => expect(screen.getByText("บันทึกลงระบบ")).toBeInTheDocument());

    const event = new Event("beforeunload", { cancelable: true }) as BeforeUnloadEvent;
    window.dispatchEvent(event);

    expect(event.defaultPrevented).toBe(false);
  });
});
