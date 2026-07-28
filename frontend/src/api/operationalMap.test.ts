import { beforeEach, describe, expect, it, vi } from "vitest";

import { apiRequest } from "./client";
import { getOperationalMap } from "./operationalMap";

vi.mock("./client", () => ({
  apiRequest: vi.fn(),
}));

const mockedApiRequest = vi.mocked(apiRequest);

beforeEach(() => {
  mockedApiRequest.mockReset();
  mockedApiRequest.mockResolvedValue({
    generated_at_utc: "2026-07-29T09:00:00",
    monitoring_areas: [],
    monitoring_zones: [],
    events: [],
    configuration_error_count: 0,
    truncated: false,
  });
});

describe("operational map API module -- read-only, exact committed endpoint", () => {
  it("GET /operations/map with no params", async () => {
    await getOperationalMap();
    expect(mockedApiRequest).toHaveBeenCalledWith("/operations/map", expect.any(Object));
  });

  it("encodes every filter param exactly", async () => {
    await getOperationalMap({
      monitoring_area_id: 3,
      risk_level: "critical",
      alert_status: "open",
      alert_only: true,
      detected_from: "2026-07-29T00:00:00",
      detected_to: "2026-07-29T23:59:00",
      limit: 250,
    });
    const [path] = mockedApiRequest.mock.calls[0];
    const params = new URLSearchParams((path as string).split("?")[1]);
    expect(params.get("monitoring_area_id")).toBe("3");
    expect(params.get("risk_level")).toBe("critical");
    expect(params.get("alert_status")).toBe("open");
    expect(params.get("alert_only")).toBe("true");
    expect(params.get("detected_from")).toBe("2026-07-29T00:00:00");
    expect(params.get("detected_to")).toBe("2026-07-29T23:59:00");
    expect(params.get("limit")).toBe("250");
  });

  it("omits unset params entirely", async () => {
    await getOperationalMap({ risk_level: "high" });
    const [path] = mockedApiRequest.mock.calls[0];
    expect(path).toBe("/operations/map?risk_level=high");
  });

  it("passes through the caller's AbortSignal", async () => {
    const controller = new AbortController();
    await getOperationalMap({}, controller.signal);
    const [, options] = mockedApiRequest.mock.calls[0];
    expect((options as { signal?: AbortSignal }).signal).toBe(controller.signal);
  });

  it("never issues a create/update/delete request -- this endpoint is read-only", async () => {
    await getOperationalMap();
    for (const call of mockedApiRequest.mock.calls) {
      const options = call[1] as { method?: string } | undefined;
      expect(options?.method === undefined || options.method === "GET").toBe(true);
    }
  });
});
