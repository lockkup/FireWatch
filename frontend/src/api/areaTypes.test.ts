import { beforeEach, describe, expect, it, vi } from "vitest";

import { apiRequest } from "./client";
import { listAreaTypes } from "./areaTypes";

vi.mock("./client", () => ({
  apiRequest: vi.fn(),
}));

const mockedApiRequest = vi.mocked(apiRequest);

beforeEach(() => {
  mockedApiRequest.mockReset();
  mockedApiRequest.mockResolvedValue([]);
});

describe("area type API module -- read-only, exact committed endpoint", () => {
  it("GET /area-types with no params", async () => {
    await listAreaTypes();
    expect(mockedApiRequest).toHaveBeenCalledWith("/area-types", expect.any(Object));
  });

  it("GET /area-types encodes skip/limit exactly", async () => {
    await listAreaTypes({ skip: 0, limit: 100 });
    const [path] = mockedApiRequest.mock.calls[0];
    const params = new URLSearchParams((path as string).split("?")[1]);
    expect(params.get("skip")).toBe("0");
    expect(params.get("limit")).toBe("100");
  });

  it("never issues a create/update/delete request -- area-type CRUD is out of Phase 4D scope", async () => {
    await listAreaTypes();
    for (const call of mockedApiRequest.mock.calls) {
      const options = call[1] as { method?: string } | undefined;
      expect(options?.method === undefined || options.method === "GET").toBe(true);
    }
  });
});
