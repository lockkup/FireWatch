import { beforeEach, describe, expect, it, vi } from "vitest";

import { apiRequest } from "./client";
import {
  createMonitoringZone,
  deactivateMonitoringZone,
  getMonitoringZone,
  listMonitoringZones,
  updateMonitoringZone,
  type MonitoringZoneCreatePayload,
} from "./monitoringZones";

vi.mock("./client", () => ({
  apiRequest: vi.fn(),
}));

const mockedApiRequest = vi.mocked(apiRequest);

beforeEach(() => {
  mockedApiRequest.mockReset();
  mockedApiRequest.mockResolvedValue({});
});

describe("monitoring zone API module -- exact paths, methods, and query encoding", () => {
  it("GET /monitoring-zones with no params", async () => {
    mockedApiRequest.mockResolvedValue([]);
    await listMonitoringZones();
    expect(mockedApiRequest).toHaveBeenCalledWith("/monitoring-zones", expect.any(Object));
  });

  it("GET /monitoring-zones encodes monitoring_area_id/area_type_id/is_active/skip/limit exactly, omitting undefined", async () => {
    mockedApiRequest.mockResolvedValue([]);
    await listMonitoringZones({ monitoring_area_id: 3, is_active: true, skip: 0, limit: 50 });
    const [path] = mockedApiRequest.mock.calls[0];
    const params = new URLSearchParams((path as string).split("?")[1]);
    expect(params.get("monitoring_area_id")).toBe("3");
    expect(params.get("is_active")).toBe("true");
    expect(params.get("skip")).toBe("0");
    expect(params.get("limit")).toBe("50");
    expect(params.has("area_type_id")).toBe(false);
  });

  it("GET /monitoring-zones encodes is_active=false explicitly (not omitted as falsy)", async () => {
    mockedApiRequest.mockResolvedValue([]);
    await listMonitoringZones({ is_active: false });
    const [path] = mockedApiRequest.mock.calls[0];
    const params = new URLSearchParams((path as string).split("?")[1]);
    expect(params.get("is_active")).toBe("false");
  });

  it("GET /monitoring-zones/{id} for getMonitoringZone", async () => {
    await getMonitoringZone(11);
    expect(mockedApiRequest).toHaveBeenCalledWith("/monitoring-zones/11", expect.any(Object));
  });

  it("POST /monitoring-zones for createMonitoringZone with an exact polygon body (no circle/line fields invented)", async () => {
    const payload: MonitoringZoneCreatePayload = {
      monitoring_area_id: 3,
      area_type_id: 5,
      zone_name: "Zone A",
      geometry_type: "polygon",
      geojson: { type: "Polygon", coordinates: [[[101, 19], [101.1, 19], [101.1, 19.1], [101, 19]]] },
      risk_score_adjustment: 10,
      priority: 0,
      alert_action: null,
      is_active: true,
    };
    await createMonitoringZone(payload);
    expect(mockedApiRequest).toHaveBeenCalledWith("/monitoring-zones", { method: "POST", body: payload });
    const [, options] = mockedApiRequest.mock.calls[0];
    const body = (options as { body: Record<string, unknown> }).body;
    expect(body).not.toHaveProperty("center_latitude");
    expect(body).not.toHaveProperty("radius_meter");
    expect(body).not.toHaveProperty("buffer_meter");
  });

  it("PUT /monitoring-zones/{id} for updateMonitoringZone with only the supplied changes", async () => {
    await updateMonitoringZone(11, { zone_name: "Renamed" });
    expect(mockedApiRequest).toHaveBeenCalledWith("/monitoring-zones/11", {
      method: "PUT",
      body: { zone_name: "Renamed" },
    });
  });

  it("PUT /monitoring-zones/{id} can send an explicit null alert_action to clear it", async () => {
    await updateMonitoringZone(11, { alert_action: null });
    expect(mockedApiRequest).toHaveBeenCalledWith("/monitoring-zones/11", {
      method: "PUT",
      body: { alert_action: null },
    });
  });

  it("never sends monitoring_area_id in an update payload (not part of the committed update schema)", async () => {
    await updateMonitoringZone(11, { zone_name: "x" });
    const [, options] = mockedApiRequest.mock.calls[0];
    const body = (options as { body: Record<string, unknown> }).body;
    expect(body).not.toHaveProperty("monitoring_area_id");
  });

  it("DELETE /monitoring-zones/{id} for deactivateMonitoringZone and resolves the committed 204 as void", async () => {
    mockedApiRequest.mockResolvedValue(undefined);
    const result = await deactivateMonitoringZone(11);
    expect(mockedApiRequest).toHaveBeenCalledWith("/monitoring-zones/11", { method: "DELETE" });
    expect(result).toBeUndefined();
  });

  it("never invents an endpoint path beyond the five committed monitoring-zone routes", async () => {
    await listMonitoringZones();
    await getMonitoringZone(1);
    await updateMonitoringZone(1, { is_active: false });
    await deactivateMonitoringZone(1);

    for (const call of mockedApiRequest.mock.calls) {
      const path = (call[0] as string).split("?")[0];
      expect(path === "/monitoring-zones" || /^\/monitoring-zones\/\d+$/.test(path)).toBe(true);
    }
  });
});
