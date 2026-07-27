import { describe, expect, it } from "vitest";

import { DEFAULT_POLL_INTERVAL_MS, MINIMUM_POLL_INTERVAL_MS, resolvePollIntervalMs } from "./pollConfig";

describe("resolvePollIntervalMs", () => {
  it("defaults to 30 seconds when unset", () => {
    expect(resolvePollIntervalMs(undefined)).toBe(30_000);
    expect(DEFAULT_POLL_INTERVAL_MS).toBe(30_000);
  });

  it("defaults to 30 seconds when blank", () => {
    expect(resolvePollIntervalMs("")).toBe(30_000);
    expect(resolvePollIntervalMs("   ")).toBe(30_000);
  });

  it("defaults to 30 seconds when non-numeric", () => {
    expect(resolvePollIntervalMs("not-a-number")).toBe(30_000);
  });

  it("defaults to 30 seconds when zero or negative", () => {
    expect(resolvePollIntervalMs("0")).toBe(30_000);
    expect(resolvePollIntervalMs("-5000")).toBe(30_000);
  });

  it("enforces the 15-second safety minimum for a too-small valid value", () => {
    expect(resolvePollIntervalMs("5000")).toBe(15_000);
    expect(resolvePollIntervalMs("1")).toBe(MINIMUM_POLL_INTERVAL_MS);
  });

  it("accepts a valid value at or above the minimum", () => {
    expect(resolvePollIntervalMs("15000")).toBe(15_000);
    expect(resolvePollIntervalMs("60000")).toBe(60_000);
  });
});
