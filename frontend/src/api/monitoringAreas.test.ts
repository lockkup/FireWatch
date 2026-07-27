import { beforeEach, describe, expect, it, vi } from "vitest";

import { apiRequest } from "./client";
import {
  createMonitoringArea,
  deactivateMonitoringArea,
  getMonitoringArea,
  listMonitoringAreas,
  updateMonitoringArea,
} from "./monitoringAreas";

vi.mock("./client", () => ({
  apiRequest: vi.fn(),
}));

const mockedApiRequest = vi.mocked(apiRequest);

beforeEach(() => {
  mockedApiRequest.mockReset();
  mockedApiRequest.mockResolvedValue({});
});

describe("monitoring area API module -- exact paths and methods", () => {
  it("GET /monitoring-areas for listMonitoringAreas with no params", async () => {
    mockedApiRequest.mockResolvedValue([]);
    await listMonitoringAreas();
    expect(mockedApiRequest).toHaveBeenCalledWith("/monitoring-areas", expect.any(Object));
  });

  it("GET /monitoring-areas encodes skip/limit exactly", async () => {
    mockedApiRequest.mockResolvedValue([]);
    await listMonitoringAreas({ skip: 20, limit: 20 });
    const [path] = mockedApiRequest.mock.calls[0];
    const params = new URLSearchParams((path as string).split("?")[1]);
    expect(params.get("skip")).toBe("20");
    expect(params.get("limit")).toBe("20");
  });

  it("GET /monitoring-areas/{id} for getMonitoringArea", async () => {
    await getMonitoringArea(7);
    expect(mockedApiRequest).toHaveBeenCalledWith("/monitoring-areas/7", expect.any(Object));
  });

  it("POST /monitoring-areas for createMonitoringArea with exact body", async () => {
    const payload = {
      area_code: "A1",
      area_name: "Area One",
      province_name: "Nan",
      district_name: "Chaloem",
      buffer_meter: 100,
      is_active: true,
    };
    await createMonitoringArea(payload);
    expect(mockedApiRequest).toHaveBeenCalledWith("/monitoring-areas", { method: "POST", body: payload });
  });

  it("PUT /monitoring-areas/{id} for updateMonitoringArea with only the supplied changes", async () => {
    await updateMonitoringArea(7, { area_name: "New Name" });
    expect(mockedApiRequest).toHaveBeenCalledWith("/monitoring-areas/7", {
      method: "PUT",
      body: { area_name: "New Name" },
    });
  });

  it("DELETE /monitoring-areas/{id} for deactivateMonitoringArea and resolves the committed 204 as void", async () => {
    mockedApiRequest.mockResolvedValue(undefined);
    const result = await deactivateMonitoringArea(7);
    expect(mockedApiRequest).toHaveBeenCalledWith("/monitoring-areas/7", { method: "DELETE" });
    expect(result).toBeUndefined();
  });

  it("never invents an endpoint path beyond the five committed monitoring-area routes", async () => {
    await listMonitoringAreas();
    await getMonitoringArea(1);
    await createMonitoringArea({
      area_code: "A",
      area_name: "A",
      province_name: "A",
      district_name: "A",
      buffer_meter: 0,
      is_active: true,
    });
    await updateMonitoringArea(1, { is_active: false });
    await deactivateMonitoringArea(1);

    for (const call of mockedApiRequest.mock.calls) {
      const path = (call[0] as string).split("?")[0];
      expect(path === "/monitoring-areas" || /^\/monitoring-areas\/\d+$/.test(path)).toBe(true);
    }
  });
});
