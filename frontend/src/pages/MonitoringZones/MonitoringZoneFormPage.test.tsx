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
import { MonitoringZoneFormPage } from "./MonitoringZoneFormPage";

vi.mock("../../api/auth");
vi.mock("../../api/areaTypes");
vi.mock("../../api/monitoringZones");
vi.mock("../../components/MonitoringGeometryPreview/MonitoringGeometryPreview", () => ({
  MonitoringGeometryPreview: () => <div data-testid="geometry-preview-stub" />,
}));
// Real Leaflet/Leaflet.draw need real browser pixel geometry (a sized
// map container, mouse->latlng projection) that jsdom does not
// provide -- MonitoringGeometryEditor has its own dedicated test file
// covering its real drawing/editing behavior; every test in this file
// interacts with the existing raw GeoJSON/number fallback fields
// instead, which read/write the exact same form state the editor
// would.
vi.mock("../../components/MonitoringGeometryEditor/MonitoringGeometryEditor", () => ({
  MonitoringGeometryEditor: ({
    onInteractionChange,
  }: {
    onInteractionChange?: (state: "idle" | "drawing" | "editing") => void;
  }) => (
    <div>
      <div data-testid="geometry-editor-stub" />
      <button type="button" data-testid="stub-start-editing" onClick={() => onInteractionChange?.("editing")}>
        stub start editing
      </button>
      <button type="button" data-testid="stub-stop-editing" onClick={() => onInteractionChange?.("idle")}>
        stub stop editing
      </button>
    </div>
  ),
}));

// See MonitoringAreas/MonitoringAreaListPage.test.tsx for why this is raised here.
configure({ asyncUtilTimeout: 800 });

const mockedAuthApi = vi.mocked(authApi);
const mockedListAreaTypes = vi.mocked(areaTypesApi.listAreaTypes);
const mockedGetZone = vi.mocked(monitoringZonesApi.getMonitoringZone);
const mockedCreateZone = vi.mocked(monitoringZonesApi.createMonitoringZone);
const mockedUpdateZone = vi.mocked(monitoringZonesApi.updateMonitoringZone);

function areaType(overrides: Partial<AreaType> = {}): AreaType {
  return {
    area_type_id: 2,
    type_code: "FOREST",
    type_name: "เขตป่า",
    description: null,
    map_color: null,
    default_risk_score: 40,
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
    priority: 0,
    alert_action: null,
    is_active: true,
    created_at: "2026-07-27T01:00:00",
    updated_at: "2026-07-27T01:00:00",
    ...overrides,
  };
}

function renderCreate(role: Role = "operator") {
  mockedAuthApi.fetchCurrentUser.mockResolvedValue({ user_id: 1, username: "tester", email: null, role });
  return render(
    <MemoryRouter initialEntries={["/monitoring-areas/5/zones/new"]}>
      <AuthProvider>
        <Routes>
          <Route path="/monitoring-areas/:areaId" element={<div>รายละเอียดพื้นที่</div>} />
          <Route path="/monitoring-areas/:areaId/zones/new" element={<MonitoringZoneFormPage mode="create" />} />
          <Route path="/monitoring-zones/:zoneId" element={<div>รายละเอียดเขตพื้นที่</div>} />
        </Routes>
      </AuthProvider>
    </MemoryRouter>,
  );
}

function renderEdit(role: Role = "operator") {
  mockedAuthApi.fetchCurrentUser.mockResolvedValue({ user_id: 1, username: "tester", email: null, role });
  return render(
    <MemoryRouter initialEntries={["/monitoring-zones/9/edit"]}>
      <AuthProvider>
        <Routes>
          <Route path="/monitoring-zones/:zoneId" element={<div>รายละเอียดเขตพื้นที่</div>} />
          <Route path="/monitoring-zones/:zoneId/edit" element={<MonitoringZoneFormPage mode="edit" />} />
        </Routes>
      </AuthProvider>
    </MemoryRouter>,
  );
}

beforeEach(() => {
  mockedAuthApi.fetchCurrentUser.mockReset();
  mockedListAreaTypes.mockReset().mockResolvedValue([areaType()]);
  mockedGetZone.mockReset();
  mockedCreateZone.mockReset();
  mockedUpdateZone.mockReset();
});

describe("MonitoringZoneFormPage -- geometry type is never invented", () => {
  it("only offers polygon/circle/line -- never point", async () => {
    renderCreate();
    await waitFor(() => expect(screen.getByLabelText("รูปแบบเขตพื้นที่")).toBeInTheDocument());
    const options = Array.from(screen.getByLabelText("รูปแบบเขตพื้นที่").querySelectorAll("option")).map(
      (option) => option.getAttribute("value"),
    );
    expect(options).toEqual(["polygon", "circle", "line"]);
  });
});

describe("MonitoringZoneFormPage -- conditional geometry fields", () => {
  it("shows the GeoJSON textarea for polygon and hides circle/line-only fields", async () => {
    renderCreate();
    await waitFor(() => expect(screen.getByLabelText("รูปแบบเขตพื้นที่")).toBeInTheDocument());
    expect(screen.getByLabelText("ข้อมูล GeoJSON")).toBeInTheDocument();
    expect(screen.queryByLabelText("รัศมี (เมตร)")).not.toBeInTheDocument();
    expect(screen.queryByLabelText("ระยะกันชน (buffer_meter)")).not.toBeInTheDocument();
  });

  it("shows circle-only fields (lat/lng/radius) and hides GeoJSON when circle is selected", async () => {
    renderCreate();
    await waitFor(() => expect(screen.getByLabelText("รูปแบบเขตพื้นที่")).toBeInTheDocument());
    fireEvent.change(screen.getByLabelText("รูปแบบเขตพื้นที่"), { target: { value: "circle" } });
    expect(screen.getByLabelText("ละติจูดจุดศูนย์กลาง")).toBeInTheDocument();
    expect(screen.getByLabelText("ลองจิจูดจุดศูนย์กลาง")).toBeInTheDocument();
    expect(screen.getByLabelText("รัศมี (เมตร)")).toBeInTheDocument();
    expect(screen.queryByLabelText("ข้อมูล GeoJSON")).not.toBeInTheDocument();
  });

  it("shows GeoJSON plus buffer_meter when line is selected", async () => {
    renderCreate();
    await waitFor(() => expect(screen.getByLabelText("รูปแบบเขตพื้นที่")).toBeInTheDocument());
    fireEvent.change(screen.getByLabelText("รูปแบบเขตพื้นที่"), { target: { value: "line" } });
    expect(screen.getByLabelText("ข้อมูล GeoJSON")).toBeInTheDocument();
    expect(screen.getByLabelText("ระยะกันชน (buffer_meter)")).toBeInTheDocument();
  });
});

describe("MonitoringZoneFormPage -- GeoJSON validation", () => {
  it("rejects malformed JSON before ever calling the API", async () => {
    renderCreate();
    await waitFor(() => expect(screen.getByLabelText("ชื่อเขตพื้นที่")).toBeInTheDocument());

    fireEvent.change(screen.getByLabelText("ประเภทพื้นที่"), { target: { value: "2" } });
    fireEvent.change(screen.getByLabelText("ชื่อเขตพื้นที่"), { target: { value: "เขตใหม่" } });
    fireEvent.change(screen.getByLabelText("ข้อมูล GeoJSON"), { target: { value: "{not valid json" } });

    fireEvent.click(screen.getByRole("button", { name: "บันทึก" }));

    expect(await screen.findByText("รูปแบบ GeoJSON ไม่ถูกต้อง (ไม่สามารถแปลงเป็น JSON ได้)")).toBeInTheDocument();
    expect(mockedCreateZone).not.toHaveBeenCalled();
  });

  it("preserves coordinates exactly (no reordering/repair) when submitting valid polygon GeoJSON", async () => {
    mockedCreateZone.mockResolvedValue(zone({ zone_id: 12 }));
    renderCreate();
    await waitFor(() => expect(screen.getByLabelText("ชื่อเขตพื้นที่")).toBeInTheDocument());

    const rawGeojson = { type: "Polygon", coordinates: [[[101.05, 19.61], [101.1, 19.6], [101.08, 19.55], [101.05, 19.61]]] };
    fireEvent.change(screen.getByLabelText("ประเภทพื้นที่"), { target: { value: "2" } });
    fireEvent.change(screen.getByLabelText("ชื่อเขตพื้นที่"), { target: { value: "เขตใหม่" } });
    fireEvent.change(screen.getByLabelText("ข้อมูล GeoJSON"), { target: { value: JSON.stringify(rawGeojson) } });

    fireEvent.click(screen.getByRole("button", { name: "บันทึก" }));

    await waitFor(() => expect(mockedCreateZone).toHaveBeenCalled());
    const payload = mockedCreateZone.mock.calls[0][0];
    expect(payload).toMatchObject({ geometry_type: "polygon", geojson: rawGeojson, monitoring_area_id: 5 });
  });
});

describe("MonitoringZoneFormPage -- circle validation", () => {
  it("requires latitude/longitude/radius before submission", async () => {
    renderCreate();
    await waitFor(() => expect(screen.getByLabelText("รูปแบบเขตพื้นที่")).toBeInTheDocument());
    fireEvent.change(screen.getByLabelText("รูปแบบเขตพื้นที่"), { target: { value: "circle" } });
    fireEvent.change(screen.getByLabelText("ประเภทพื้นที่"), { target: { value: "2" } });
    fireEvent.change(screen.getByLabelText("ชื่อเขตพื้นที่"), { target: { value: "เขตใหม่" } });

    fireEvent.click(screen.getByRole("button", { name: "บันทึก" }));

    expect(await screen.findByText("กรุณากรอกรัศมี (radius) มากกว่า 0")).toBeInTheDocument();
    expect(mockedCreateZone).not.toHaveBeenCalled();
  });

  it("submits exact circle fields without inventing a risk score or distance calculation", async () => {
    mockedCreateZone.mockResolvedValue(zone({ zone_id: 20 }));
    renderCreate();
    await waitFor(() => expect(screen.getByLabelText("รูปแบบเขตพื้นที่")).toBeInTheDocument());
    fireEvent.change(screen.getByLabelText("รูปแบบเขตพื้นที่"), { target: { value: "circle" } });
    fireEvent.change(screen.getByLabelText("ประเภทพื้นที่"), { target: { value: "2" } });
    fireEvent.change(screen.getByLabelText("ชื่อเขตพื้นที่"), { target: { value: "เขตใหม่" } });
    fireEvent.change(screen.getByLabelText("ละติจูดจุดศูนย์กลาง"), { target: { value: "19.5" } });
    fireEvent.change(screen.getByLabelText("ลองจิจูดจุดศูนย์กลาง"), { target: { value: "101.2" } });
    fireEvent.change(screen.getByLabelText("รัศมี (เมตร)"), { target: { value: "300" } });
    fireEvent.change(screen.getByLabelText("ค่าปรับคะแนนความเสี่ยง"), { target: { value: "15" } });

    fireEvent.click(screen.getByRole("button", { name: "บันทึก" }));

    await waitFor(() => expect(mockedCreateZone).toHaveBeenCalled());
    const payload = mockedCreateZone.mock.calls[0][0];
    expect(payload).toMatchObject({
      geometry_type: "circle",
      center_latitude: 19.5,
      center_longitude: 101.2,
      radius_meter: 300,
      risk_score_adjustment: 15,
    });
    expect(payload).not.toHaveProperty("geojson");
  });
});

describe("MonitoringZoneFormPage -- backend errors surface safely, never a mock success", () => {
  it("shows the backend's exact 422 message and does not navigate away", async () => {
    mockedCreateZone.mockRejectedValue(
      new ApiError(422, "monitoring_area_id does not reference an active monitoring area."),
    );
    renderCreate();
    await waitFor(() => expect(screen.getByLabelText("ชื่อเขตพื้นที่")).toBeInTheDocument());

    fireEvent.change(screen.getByLabelText("ประเภทพื้นที่"), { target: { value: "2" } });
    fireEvent.change(screen.getByLabelText("ชื่อเขตพื้นที่"), { target: { value: "เขตใหม่" } });
    fireEvent.change(screen.getByLabelText("ข้อมูล GeoJSON"), {
      target: { value: JSON.stringify({ type: "Polygon", coordinates: [] }) },
    });

    fireEvent.click(screen.getByRole("button", { name: "บันทึก" }));

    await waitFor(() =>
      expect(screen.getByText("monitoring_area_id does not reference an active monitoring area.")).toBeInTheDocument(),
    );
    expect(screen.queryByText("รายละเอียดเขตพื้นที่")).not.toBeInTheDocument();
  });
});

describe("MonitoringZoneFormPage -- area types", () => {
  it("shows a loading state, then disables inactive types except the zone's own currently-assigned type", async () => {
    mockedListAreaTypes.mockResolvedValue([
      areaType({ area_type_id: 2, type_name: "เขตป่า", is_active: true }),
      areaType({ area_type_id: 3, type_name: "เขตปิดใช้งาน", is_active: false }),
    ]);
    mockedGetZone.mockResolvedValue(zone({ area_type_id: 3 }));
    renderEdit();

    await waitFor(() => expect(screen.getByLabelText("ประเภทพื้นที่")).toBeInTheDocument());
    const select = screen.getByLabelText("ประเภทพื้นที่") as HTMLSelectElement;
    const options = Array.from(select.querySelectorAll("option"));
    const inactiveOwnOption = options.find((option) => option.value === "3")!;
    expect(inactiveOwnOption.disabled).toBe(false);
  });

  it("disables an inactive type that is not the zone's own current type", async () => {
    mockedListAreaTypes.mockResolvedValue([
      areaType({ area_type_id: 2, type_name: "เขตป่า", is_active: true }),
      areaType({ area_type_id: 3, type_name: "เขตปิดใช้งาน", is_active: false }),
    ]);
    renderCreate();
    await waitFor(() => expect(screen.getByLabelText("ประเภทพื้นที่")).toBeInTheDocument());
    const select = screen.getByLabelText("ประเภทพื้นที่") as HTMLSelectElement;
    const disabledOption = Array.from(select.querySelectorAll("option")).find((option) => option.value === "3")!;
    expect(disabledOption.disabled).toBe(true);
  });

  it("shows a message when there are no area types available", async () => {
    mockedListAreaTypes.mockResolvedValue([]);
    renderCreate();
    await waitFor(() => expect(screen.getByText("ยังไม่มีประเภทพื้นที่ในระบบ กรุณาติดต่อผู้ดูแลระบบ")).toBeInTheDocument());
  });

  it("shows a retryable error when loading area types fails", async () => {
    mockedListAreaTypes.mockRejectedValue(new ApiError(503, "Area type service is temporarily unavailable."));
    renderCreate();
    await waitFor(() =>
      expect(screen.getByText("Area type service is temporarily unavailable.")).toBeInTheDocument(),
    );
  });
});

describe("MonitoringZoneFormPage -- edit / explicit null vs omitted", () => {
  it("loads the existing zone and only sends changed fields, omitting untouched geometry", async () => {
    mockedGetZone.mockResolvedValue(zone());
    mockedUpdateZone.mockResolvedValue(zone({ zone_name: "ชื่อใหม่" }));
    renderEdit();

    await waitFor(() => expect(screen.getByDisplayValue("เขตทดสอบ")).toBeInTheDocument());
    fireEvent.change(screen.getByLabelText("ชื่อเขตพื้นที่"), { target: { value: "ชื่อใหม่" } });
    fireEvent.click(screen.getByRole("button", { name: "บันทึก" }));

    await waitFor(() => expect(mockedUpdateZone).toHaveBeenCalledWith(9, { zone_name: "ชื่อใหม่" }));
  });

  it("sends an explicit null to clear a previously-set alert_action", async () => {
    mockedGetZone.mockResolvedValue(zone({ alert_action: "แจ้งเตือนหน่วยลาดตระเวน" }));
    mockedUpdateZone.mockResolvedValue(zone({ alert_action: null }));
    renderEdit();

    await waitFor(() => expect(screen.getByDisplayValue("แจ้งเตือนหน่วยลาดตระเวน")).toBeInTheDocument());
    fireEvent.change(screen.getByLabelText("คำแนะนำการแจ้งเตือน (ไม่บังคับ)"), { target: { value: "" } });
    fireEvent.click(screen.getByRole("button", { name: "บันทึก" }));

    await waitFor(() => expect(mockedUpdateZone).toHaveBeenCalledWith(9, { alert_action: null }));
  });

  it("does not resubmit geometry when it was never touched", async () => {
    mockedGetZone.mockResolvedValue(zone());
    mockedUpdateZone.mockResolvedValue(zone({ priority: 3 }));
    renderEdit();

    await waitFor(() => expect(screen.getByDisplayValue("เขตทดสอบ")).toBeInTheDocument());
    fireEvent.change(screen.getByLabelText("ลำดับความสำคัญ (priority)"), { target: { value: "3" } });
    fireEvent.click(screen.getByRole("button", { name: "บันทึก" }));

    await waitFor(() => expect(mockedUpdateZone).toHaveBeenCalledWith(9, { priority: 3 }));
  });
});

describe("MonitoringZoneFormPage -- role gating", () => {
  it.each(["field_officer", "viewer"] as const)(
    "role=%s never sees the form and never calls any API",
    async (role) => {
      renderCreate(role);
      await waitFor(() => expect(screen.getByText("คุณไม่มีสิทธิ์เข้าถึงหน้านี้")).toBeInTheDocument());
      expect(mockedListAreaTypes).not.toHaveBeenCalled();
      expect(mockedCreateZone).not.toHaveBeenCalled();
    },
  );
});

describe("MonitoringZoneFormPage -- interaction-state submission gating (Phase 6.1E-R3F2)", () => {
  it("disables submission while drawing/editing is active", async () => {
    renderCreate();
    await waitFor(() => expect(screen.getByTestId("stub-start-editing")).toBeInTheDocument());

    fireEvent.click(screen.getByTestId("stub-start-editing"));

    expect(screen.getByRole("button", { name: "บันทึก" })).toBeDisabled();
  });

  it("shows the active-interaction guidance while interacting", async () => {
    renderCreate();
    await waitFor(() => expect(screen.getByTestId("stub-start-editing")).toBeInTheDocument());

    fireEvent.click(screen.getByTestId("stub-start-editing"));

    expect(screen.getByText("กำลังแก้ไขรูปทรง กรุณากด ‘ยืนยันการแก้ไข’ บนแผนที่ก่อน")).toBeInTheDocument();
  });

  it("does not submit even if the (disabled) button is clicked while interacting", async () => {
    renderCreate();
    await waitFor(() => expect(screen.getByTestId("stub-start-editing")).toBeInTheDocument());
    fireEvent.click(screen.getByTestId("stub-start-editing"));

    fireEvent.click(screen.getByRole("button", { name: "บันทึก" }));

    expect(mockedCreateZone).not.toHaveBeenCalled();
  });

  it("resumes normal submission once interaction is confirmed", async () => {
    mockedCreateZone.mockResolvedValue(zone({ zone_id: 30 }));
    renderCreate();
    await waitFor(() => expect(screen.getByTestId("stub-start-editing")).toBeInTheDocument());
    fireEvent.click(screen.getByTestId("stub-start-editing"));
    expect(screen.getByRole("button", { name: "บันทึก" })).toBeDisabled();

    fireEvent.click(screen.getByTestId("stub-stop-editing"));
    expect(screen.getByRole("button", { name: "บันทึก" })).not.toBeDisabled();

    fireEvent.change(screen.getByLabelText("ประเภทพื้นที่"), { target: { value: "2" } });
    fireEvent.change(screen.getByLabelText("ชื่อเขตพื้นที่"), { target: { value: "เขตใหม่" } });
    fireEvent.change(screen.getByLabelText("ข้อมูล GeoJSON"), {
      target: { value: JSON.stringify({ type: "Polygon", coordinates: [[[100, 19], [100.2, 19], [100, 19]]] }) },
    });
    fireEvent.click(screen.getByRole("button", { name: "บันทึก" }));

    await waitFor(() => expect(mockedCreateZone).toHaveBeenCalled());
  });
});

describe("MonitoringZoneFormPage -- geometry-type-change confirmation regression guard (Phase 6.1E-R3F2)", () => {
  // The confirm-before-clearing logic (handleGeometryTypeChange) lives
  // in this page, not the editor -- Phase 6.1E-R3F2 must not touch it.
  // The replace-geometry confirmation (drawing a new shape over an
  // unsaved one) lives inside MonitoringGeometryEditor itself, which is
  // stubbed out above -- that behavior stays covered by its own
  // dedicated test in MonitoringGeometryEditor.test.tsx.
  it("asks for confirmation before clearing unsaved geometry on type change, and preserves type+geometry when declined", async () => {
    renderCreate();
    await waitFor(() => expect(screen.getByLabelText("ข้อมูล GeoJSON")).toBeInTheDocument());
    const geojson = { type: "Polygon", coordinates: [[[100, 19], [100.2, 19], [100, 19]]] };
    fireEvent.change(screen.getByLabelText("ข้อมูล GeoJSON"), { target: { value: JSON.stringify(geojson) } });
    const confirmSpy = vi.spyOn(window, "confirm").mockReturnValue(false);

    fireEvent.change(screen.getByLabelText("รูปแบบเขตพื้นที่"), { target: { value: "circle" } });

    expect(confirmSpy).toHaveBeenCalled();
    expect(screen.getByLabelText("รูปแบบเขตพื้นที่")).toHaveValue("polygon");
    expect(screen.getByLabelText("ข้อมูล GeoJSON")).toHaveValue(JSON.stringify(geojson));
    confirmSpy.mockRestore();
  });

  it("clears geometry and switches type when the change is confirmed", async () => {
    renderCreate();
    await waitFor(() => expect(screen.getByLabelText("ข้อมูล GeoJSON")).toBeInTheDocument());
    fireEvent.change(screen.getByLabelText("ข้อมูล GeoJSON"), {
      target: { value: JSON.stringify({ type: "Polygon", coordinates: [[[100, 19], [100.2, 19], [100, 19]]] }) },
    });
    const confirmSpy = vi.spyOn(window, "confirm").mockReturnValue(true);

    fireEvent.change(screen.getByLabelText("รูปแบบเขตพื้นที่"), { target: { value: "circle" } });

    expect(screen.getByLabelText("รูปแบบเขตพื้นที่")).toHaveValue("circle");
    expect(screen.queryByLabelText("ข้อมูล GeoJSON")).not.toBeInTheDocument();
    confirmSpy.mockRestore();
  });
});
