import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";
import { beforeEach, describe, expect, it, vi } from "vitest";

import * as authApi from "../../api/auth";
import type { Role } from "../../api/auth";
import { ApiError } from "../../api/client";
import * as monitoringAreasApi from "../../api/monitoringAreas";
import type { MonitoringArea } from "../../api/monitoringAreas";
import { AuthProvider } from "../../auth/AuthContext";
import { MonitoringAreaListPage } from "./MonitoringAreaListPage";

vi.mock("../../api/auth");
vi.mock("../../api/monitoringAreas");

const mockedAuthApi = vi.mocked(authApi);
const mockedListAreas = vi.mocked(monitoringAreasApi.listMonitoringAreas);

function area(overrides: Partial<MonitoringArea> = {}): MonitoringArea {
  return {
    monitoring_area_id: 1,
    area_code: "A1",
    area_name: "พื้นที่หนึ่ง",
    province_name: "น่าน",
    district_name: "เฉลิมพระเกียรติ",
    buffer_meter: 100,
    is_active: true,
    boundary_geojson: null,
    boundary_source: null,
    boundary_version: null,
    created_at: "2026-07-27T01:00:00",
    updated_at: "2026-07-27T01:00:00",
    ...overrides,
  };
}

function renderPage(role: Role = "operator") {
  mockedAuthApi.fetchCurrentUser.mockResolvedValue({ user_id: 1, username: "tester", email: null, role });
  return render(
    <MemoryRouter>
      <AuthProvider>
        <MonitoringAreaListPage />
      </AuthProvider>
    </MemoryRouter>,
  );
}

beforeEach(() => {
  mockedAuthApi.fetchCurrentUser.mockReset();
  mockedListAreas.mockReset();
});

describe("MonitoringAreaListPage -- rendering", () => {
  it("shows a loading state, then the list", async () => {
    mockedListAreas.mockResolvedValue([area()]);
    renderPage();
    expect(screen.getByRole("status")).toBeInTheDocument();
    await waitFor(() => expect(screen.getAllByText("A1").length).toBeGreaterThan(0));
    expect(screen.getAllByText("พื้นที่หนึ่ง").length).toBeGreaterThan(0);
    expect(screen.getAllByText("น่าน").length).toBeGreaterThan(0);
  });

  it("shows an empty state when there are no areas", async () => {
    mockedListAreas.mockResolvedValue([]);
    renderPage();
    await waitFor(() => expect(screen.getByText("ยังไม่มีพื้นที่เฝ้าระวัง")).toBeInTheDocument());
  });

  it("shows a safe retryable error and recovers on retry", async () => {
    mockedListAreas.mockRejectedValueOnce(new ApiError(503, "Monitoring area service is temporarily unavailable."));
    mockedListAreas.mockResolvedValueOnce([area()]);
    renderPage();
    await waitFor(() =>
      expect(screen.getByText("Monitoring area service is temporarily unavailable.")).toBeInTheDocument(),
    );
    fireEvent.click(screen.getByRole("button", { name: "ลองใหม่อีกครั้ง" }));
    await waitFor(() => expect(screen.getAllByText("A1").length).toBeGreaterThan(0));
  });

  it("shows boundary presence/absence correctly", async () => {
    mockedListAreas.mockResolvedValue([
      area({ monitoring_area_id: 1, area_code: "A1", boundary_geojson: null }),
      area({ monitoring_area_id: 2, area_code: "A2", boundary_geojson: { type: "Polygon", coordinates: [] } }),
    ]);
    renderPage();
    await waitFor(() => expect(screen.getAllByText("ยังไม่มีขอบเขต").length).toBeGreaterThan(0));
    expect(screen.getAllByText("มีขอบเขต").length).toBeGreaterThan(0);
  });

  it("disables the previous-page button on the first page and next when a short page is returned", async () => {
    mockedListAreas.mockResolvedValue([area()]);
    renderPage();
    await waitFor(() => expect(screen.getAllByText("A1").length).toBeGreaterThan(0));
    expect(screen.getByRole("button", { name: "ก่อนหน้า" })).toBeDisabled();
    expect(screen.getByRole("button", { name: "ถัดไป" })).toBeDisabled();
  });
});

describe("MonitoringAreaListPage -- role gating", () => {
  it.each(["admin", "operator"] as const)(
    "role=%s can view the list and sees the create link",
    async (role) => {
      mockedListAreas.mockResolvedValue([area()]);
      renderPage(role);
      await waitFor(() => expect(screen.getAllByText("A1").length).toBeGreaterThan(0));
      expect(screen.getByRole("link", { name: /เพิ่มพื้นที่เฝ้าระวัง/ })).toBeInTheDocument();
    },
  );

  it.each(["field_officer", "viewer"] as const)(
    "role=%s never calls the API and sees a permission-denied message",
    async (role) => {
      renderPage(role);
      await waitFor(() =>
        expect(screen.getByText("คุณไม่มีสิทธิ์เข้าถึงหน้าจัดการพื้นที่เฝ้าระวังนี้")).toBeInTheDocument(),
      );
      expect(mockedListAreas).not.toHaveBeenCalled();
    },
  );
});
