import { beforeEach, describe, expect, it, vi } from "vitest";

import { apiRequest } from "./client";
import {
  acknowledgeFireAlert,
  buildFireAlertQuery,
  getFireAlert,
  listFireAlerts,
  resolveFireAlert,
} from "./fireAlerts";

vi.mock("./client", () => ({
  apiRequest: vi.fn(),
}));

const mockedApiRequest = vi.mocked(apiRequest);

beforeEach(() => {
  mockedApiRequest.mockReset();
  mockedApiRequest.mockResolvedValue([]);
});

describe("buildFireAlertQuery", () => {
  it("omits undefined, null, and empty-string filters", () => {
    expect(
      buildFireAlertQuery({
        alert_status: undefined,
        severity: undefined,
        monitoring_area_id: undefined,
        skip: 0,
        limit: 20,
      }),
    ).toBe("?skip=0&limit=20");
  });

  it("serializes every supplied filter with its exact backend name", () => {
    const query = buildFireAlertQuery({
      alert_status: "open",
      severity: "critical",
      monitoring_area_id: 5,
      zone_id: 9,
      hotspot_id: 3,
      created_from: "2026-07-27T01:00:00",
      created_to: "2026-07-27T05:00:00",
      skip: 20,
      limit: 20,
    });
    const params = new URLSearchParams(query.slice(1));

    expect(params.get("alert_status")).toBe("open");
    expect(params.get("severity")).toBe("critical");
    expect(params.get("monitoring_area_id")).toBe("5");
    expect(params.get("zone_id")).toBe("9");
    expect(params.get("hotspot_id")).toBe("3");
    expect(params.get("created_from")).toBe("2026-07-27T01:00:00");
    expect(params.get("created_to")).toBe("2026-07-27T05:00:00");
    expect(params.get("skip")).toBe("20");
    expect(params.get("limit")).toBe("20");
  });

  it("returns an empty string when every filter is omitted", () => {
    expect(buildFireAlertQuery({})).toBe("");
  });
});

describe("fire alert API module -- exact paths", () => {
  it("GET /fire-alerts for listFireAlerts", async () => {
    await listFireAlerts({ severity: "high" });
    expect(mockedApiRequest).toHaveBeenCalledWith("/fire-alerts?severity=high", expect.any(Object));
  });

  it("GET /fire-alerts/{alert_id} for getFireAlert", async () => {
    mockedApiRequest.mockResolvedValue({});
    await getFireAlert(42);
    expect(mockedApiRequest).toHaveBeenCalledWith("/fire-alerts/42", expect.any(Object));
  });

  it("POST /fire-alerts/{alert_id}/acknowledge for acknowledgeFireAlert", async () => {
    mockedApiRequest.mockResolvedValue({});
    await acknowledgeFireAlert(42);
    expect(mockedApiRequest).toHaveBeenCalledWith("/fire-alerts/42/acknowledge", { method: "POST" });
  });

  it("POST /fire-alerts/{alert_id}/resolve for resolveFireAlert", async () => {
    mockedApiRequest.mockResolvedValue({});
    await resolveFireAlert(42);
    expect(mockedApiRequest).toHaveBeenCalledWith("/fire-alerts/42/resolve", { method: "POST" });
  });

  it("never sends a create/update/delete request for fire alerts", async () => {
    await listFireAlerts();
    for (const call of mockedApiRequest.mock.calls) {
      const options = call[1] as { method?: string } | undefined;
      expect(options?.method === undefined || options.method === "GET" || options.method === "POST").toBe(true);
    }
  });
});
