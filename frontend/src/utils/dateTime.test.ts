import { describe, expect, it } from "vitest";

import { bangkokLocalInputToUtcIso, formatBangkok, isCreatedRangeValid } from "./dateTime";

describe("formatBangkok", () => {
  it("converts a naive-UTC backend timestamp into Bangkok local time", () => {
    // 2026-07-27T01:00:00 UTC == 2026-07-27T08:00 Bangkok (UTC+7).
    const formatted = formatBangkok("2026-07-27T01:00:00");
    expect(formatted).toContain("2026");
    expect(formatted).toContain("08:00");
  });

  it("handles a value that already carries a timezone suffix", () => {
    const formatted = formatBangkok("2026-07-27T01:00:00Z");
    expect(formatted).toContain("08:00");
  });

  it("returns a safe placeholder for null/undefined/invalid input", () => {
    expect(formatBangkok(null)).toBe("-");
    expect(formatBangkok(undefined)).toBe("-");
    expect(formatBangkok("not-a-date")).toBe("-");
  });
});

describe("bangkokLocalInputToUtcIso", () => {
  it("converts a Bangkok wall-clock datetime-local value to naive UTC", () => {
    // 08:00 Bangkok (UTC+7) == 01:00 UTC, same day.
    expect(bangkokLocalInputToUtcIso("2026-07-27T08:00")).toBe("2026-07-27T01:00:00");
  });

  it("carries seconds through when supplied", () => {
    expect(bangkokLocalInputToUtcIso("2026-07-27T08:00:30")).toBe("2026-07-27T01:00:30");
  });

  it("rolls over to the previous UTC day when Bangkok time is before 07:00", () => {
    // 02:00 Bangkok on the 27th == 19:00 UTC on the 26th.
    expect(bangkokLocalInputToUtcIso("2026-07-27T02:00")).toBe("2026-07-26T19:00:00");
  });

  it("returns null for an empty value", () => {
    expect(bangkokLocalInputToUtcIso("")).toBeNull();
  });

  it("returns null for an unparseable value", () => {
    expect(bangkokLocalInputToUtcIso("not-a-date")).toBeNull();
  });

  it("never appends a timezone suffix -- output is a naive datetime", () => {
    const result = bangkokLocalInputToUtcIso("2026-07-27T08:00");
    expect(result).not.toMatch(/Z|[+-]\d{2}:\d{2}$/);
  });
});

describe("isCreatedRangeValid", () => {
  it("accepts a from time before the to time", () => {
    expect(isCreatedRangeValid("2026-07-27T01:00:00", "2026-07-27T05:00:00")).toBe(true);
  });

  it("accepts an identical from/to time (inclusive)", () => {
    expect(isCreatedRangeValid("2026-07-27T01:00:00", "2026-07-27T01:00:00")).toBe(true);
  });

  it("rejects a to time earlier than the from time", () => {
    expect(isCreatedRangeValid("2026-07-27T05:00:00", "2026-07-27T01:00:00")).toBe(false);
  });

  it("treats a missing bound as valid (nothing to compare)", () => {
    expect(isCreatedRangeValid(null, "2026-07-27T01:00:00")).toBe(true);
    expect(isCreatedRangeValid("2026-07-27T01:00:00", null)).toBe(true);
    expect(isCreatedRangeValid(null, null)).toBe(true);
  });
});
