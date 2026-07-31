import { configure, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { MemoryRouter, Route, Routes } from "react-router-dom";
import { beforeEach, describe, expect, it, vi } from "vitest";

import * as authApi from "../../api/auth";
import type { Role } from "../../api/auth";
import { ApiError } from "../../api/client";
import * as monitoringAreasApi from "../../api/monitoringAreas";
import type { MonitoringArea } from "../../api/monitoringAreas";
import { AuthProvider } from "../../auth/AuthContext";
import { MonitoringAreaFormPage } from "./MonitoringAreaFormPage";

vi.mock("../../api/auth");
vi.mock("../../api/monitoringAreas");

// See MonitoringAreaListPage.test.tsx for why this is raised here.
configure({ asyncUtilTimeout: 800 });

const mockedAuthApi = vi.mocked(authApi);
const mockedGetArea = vi.mocked(monitoringAreasApi.getMonitoringArea);
const mockedCreateArea = vi.mocked(monitoringAreasApi.createMonitoringArea);
const mockedUpdateArea = vi.mocked(monitoringAreasApi.updateMonitoringArea);

function area(overrides: Partial<MonitoringArea> = {}): MonitoringArea {
  return {
    monitoring_area_id: 3,
    area_code: "A3",
    area_name: "พื้นที่สาม",
    province_name: "น่าน",
    district_name: "เฉลิมพระเกียรติ",
    buffer_meter: 50,
    is_active: true,
    boundary_geojson: null,
    boundary_source: null,
    boundary_version: null,
    created_at: "2026-07-27T01:00:00",
    updated_at: "2026-07-27T01:00:00",
    ...overrides,
  };
}

function renderCreate(role: Role = "operator") {
  mockedAuthApi.fetchCurrentUser.mockResolvedValue({ user_id: 1, username: "tester", email: null, role });
  return render(
    <MemoryRouter initialEntries={["/monitoring-areas/new"]}>
      <AuthProvider>
        <Routes>
          <Route path="/monitoring-areas/new" element={<MonitoringAreaFormPage mode="create" />} />
          <Route path="/monitoring-areas/:areaId" element={<div>รายละเอียดพื้นที่</div>} />
        </Routes>
      </AuthProvider>
    </MemoryRouter>,
  );
}

function renderEdit(role: Role = "operator") {
  mockedAuthApi.fetchCurrentUser.mockResolvedValue({ user_id: 1, username: "tester", email: null, role });
  return render(
    <MemoryRouter initialEntries={["/monitoring-areas/3/edit"]}>
      <AuthProvider>
        <Routes>
          <Route path="/monitoring-areas/:areaId/edit" element={<MonitoringAreaFormPage mode="edit" />} />
          <Route path="/monitoring-areas/:areaId" element={<div>รายละเอียดพื้นที่</div>} />
        </Routes>
      </AuthProvider>
    </MemoryRouter>,
  );
}

beforeEach(() => {
  mockedAuthApi.fetchCurrentUser.mockReset();
  mockedGetArea.mockReset();
  mockedCreateArea.mockReset();
  mockedUpdateArea.mockReset();
});

describe("MonitoringAreaFormPage -- create", () => {
  it("blocks submission with a validation message when required fields are empty", async () => {
    renderCreate();
    await waitFor(() => expect(screen.getByRole("button", { name: "บันทึก" })).toBeInTheDocument());
    fireEvent.click(screen.getByRole("button", { name: "บันทึก" }));
    expect(await screen.findByText("กรุณากรอกรหัสพื้นที่")).toBeInTheDocument();
    expect(mockedCreateArea).not.toHaveBeenCalled();
  });

  it("submits only the committed fields and navigates to the detail page on success", async () => {
    mockedCreateArea.mockResolvedValue(area());
    renderCreate();
    await waitFor(() => expect(screen.getByLabelText("รหัสพื้นที่")).toBeInTheDocument());

    fireEvent.change(screen.getByLabelText("รหัสพื้นที่"), { target: { value: "A3" } });
    fireEvent.change(screen.getByLabelText("ชื่อพื้นที่"), { target: { value: "พื้นที่สาม" } });
    fireEvent.change(screen.getByLabelText("จังหวัด"), { target: { value: "น่าน" } });
    fireEvent.change(screen.getByLabelText("อำเภอ"), { target: { value: "เฉลิมพระเกียรติ" } });
    fireEvent.change(screen.getByLabelText("ระยะกันชน (เมตร)"), { target: { value: "50" } });

    fireEvent.click(screen.getByRole("button", { name: "บันทึก" }));

    await waitFor(() =>
      expect(mockedCreateArea).toHaveBeenCalledWith({
        area_code: "A3",
        area_name: "พื้นที่สาม",
        province_name: "น่าน",
        district_name: "เฉลิมพระเกียรติ",
        buffer_meter: 50,
        is_active: true,
      }),
    );
    await waitFor(() => expect(screen.getByText("รายละเอียดพื้นที่")).toBeInTheDocument());
  });

  it("never reports success until the backend confirms -- shows a safe 409 message and does not navigate", async () => {
    mockedCreateArea.mockRejectedValue(new ApiError(409, "A monitoring area with this code already exists."));
    renderCreate();
    await waitFor(() => expect(screen.getByLabelText("รหัสพื้นที่")).toBeInTheDocument());

    fireEvent.change(screen.getByLabelText("รหัสพื้นที่"), { target: { value: "A3" } });
    fireEvent.change(screen.getByLabelText("ชื่อพื้นที่"), { target: { value: "พื้นที่สาม" } });
    fireEvent.change(screen.getByLabelText("จังหวัด"), { target: { value: "น่าน" } });
    fireEvent.change(screen.getByLabelText("อำเภอ"), { target: { value: "เฉลิมพระเกียรติ" } });

    fireEvent.click(screen.getByRole("button", { name: "บันทึก" }));

    await waitFor(() =>
      expect(screen.getByText("มีรหัสพื้นที่นี้อยู่แล้วในระบบ กรุณาใช้รหัสอื่น")).toBeInTheDocument(),
    );
    expect(screen.queryByText("รายละเอียดพื้นที่")).not.toBeInTheDocument();
  });
});

describe("MonitoringAreaFormPage -- edit", () => {
  it("loads existing values and submits only the changed fields", async () => {
    mockedGetArea.mockResolvedValue(area());
    mockedUpdateArea.mockResolvedValue(area({ area_name: "ชื่อใหม่" }));
    renderEdit();

    await waitFor(() => expect(screen.getByDisplayValue("A3")).toBeInTheDocument());
    fireEvent.change(screen.getByLabelText("ชื่อพื้นที่"), { target: { value: "ชื่อใหม่" } });
    fireEvent.click(screen.getByRole("button", { name: "บันทึก" }));

    await waitFor(() => expect(mockedUpdateArea).toHaveBeenCalledWith(3, { area_name: "ชื่อใหม่" }));
  });

  it("shows a safe 503 message on persistence failure", async () => {
    mockedGetArea.mockResolvedValue(area());
    mockedUpdateArea.mockRejectedValue(new ApiError(503, "Monitoring area service is temporarily unavailable."));
    renderEdit();

    await waitFor(() => expect(screen.getByDisplayValue("A3")).toBeInTheDocument());
    fireEvent.change(screen.getByLabelText("ชื่อพื้นที่"), { target: { value: "ชื่อใหม่" } });
    fireEvent.click(screen.getByRole("button", { name: "บันทึก" }));

    await waitFor(() =>
      expect(screen.getByText("Monitoring area service is temporarily unavailable.")).toBeInTheDocument(),
    );
  });
});

describe("MonitoringAreaFormPage -- role gating", () => {
  it.each(["field_officer", "viewer"] as const)(
    "role=%s never sees the form and never calls the API",
    async (role) => {
      renderCreate(role);
      await waitFor(() => expect(screen.getByText("คุณไม่มีสิทธิ์เข้าถึงหน้านี้")).toBeInTheDocument());
      expect(mockedCreateArea).not.toHaveBeenCalled();
      expect(screen.queryByLabelText("รหัสพื้นที่")).not.toBeInTheDocument();
    },
  );
});
