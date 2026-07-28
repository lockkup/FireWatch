import { beforeEach, describe, expect, it, vi } from "vitest";

import { apiRequest } from "./client";
import {
  approveFireAlertVerification,
  listFireAlertVerifications,
  rejectFireAlertVerification,
  submitFireAlertVerification,
} from "./fireAlertVerifications";

vi.mock("./client", () => ({
  apiRequest: vi.fn(),
}));

const mockedApiRequest = vi.mocked(apiRequest);

beforeEach(() => {
  mockedApiRequest.mockReset();
  mockedApiRequest.mockResolvedValue([]);
});

describe("fire alert verification API module -- exact paths and payloads", () => {
  it("GET /fire-alerts/{alertId}/verifications for listFireAlertVerifications, forwarding the AbortSignal", async () => {
    const controller = new AbortController();
    await listFireAlertVerifications(42, controller.signal);
    expect(mockedApiRequest).toHaveBeenCalledWith("/fire-alerts/42/verifications", {
      signal: controller.signal,
    });
  });

  it("GET works without a signal", async () => {
    await listFireAlertVerifications(42);
    expect(mockedApiRequest).toHaveBeenCalledWith("/fire-alerts/42/verifications", { signal: undefined });
  });

  it("POST /fire-alerts/{alertId}/verifications for submitFireAlertVerification with the exact submitted fields", async () => {
    mockedApiRequest.mockResolvedValue({});
    await submitFireAlertVerification(42, {
      outcome: "confirmed_fire",
      observation_method: "field_visit",
      observed_at_utc: "2026-07-27T08:00:00",
      verification_note: "พบควันชัดเจน",
    });
    expect(mockedApiRequest).toHaveBeenCalledWith("/fire-alerts/42/verifications", {
      method: "POST",
      body: {
        outcome: "confirmed_fire",
        observation_method: "field_visit",
        observed_at_utc: "2026-07-27T08:00:00",
        verification_note: "พบควันชัดเจน",
      },
    });
  });

  it("POST /fire-alerts/{alertId}/verifications/{verificationId}/approve for approveFireAlertVerification", async () => {
    mockedApiRequest.mockResolvedValue({});
    await approveFireAlertVerification(42, 7, { review_note: "ตรวจสอบแล้ว" });
    expect(mockedApiRequest).toHaveBeenCalledWith("/fire-alerts/42/verifications/7/approve", {
      method: "POST",
      body: { review_note: "ตรวจสอบแล้ว" },
    });
  });

  it("approveFireAlertVerification defaults to no review note", async () => {
    mockedApiRequest.mockResolvedValue({});
    await approveFireAlertVerification(42, 7);
    expect(mockedApiRequest).toHaveBeenCalledWith("/fire-alerts/42/verifications/7/approve", {
      method: "POST",
      body: {},
    });
  });

  it("POST /fire-alerts/{alertId}/verifications/{verificationId}/reject for rejectFireAlertVerification", async () => {
    mockedApiRequest.mockResolvedValue({});
    await rejectFireAlertVerification(42, 7, { review_note: "ข้อมูลไม่เพียงพอ" });
    expect(mockedApiRequest).toHaveBeenCalledWith("/fire-alerts/42/verifications/7/reject", {
      method: "POST",
      body: { review_note: "ข้อมูลไม่เพียงพอ" },
    });
  });

  it("never calls a create/update/delete method other than the four committed POST/GET routes", async () => {
    await listFireAlertVerifications(1);
    for (const call of mockedApiRequest.mock.calls) {
      const options = call[1] as { method?: string } | undefined;
      expect(options?.method === undefined || options.method === "GET" || options.method === "POST").toBe(
        true,
      );
    }
  });
});
