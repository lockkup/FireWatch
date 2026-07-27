import { describe, expect, it } from "vitest";

import { SEVERITY_LABELS_TH, STATUS_LABELS_TH, canShowAcknowledge, canShowResolve } from "./fireAlertPresentation";

describe("severity/status labels", () => {
  it("has the exact required Thai labels", () => {
    expect(SEVERITY_LABELS_TH.high).toBe("สูง");
    expect(SEVERITY_LABELS_TH.critical).toBe("วิกฤต");
    expect(STATUS_LABELS_TH.open).toBe("ยังไม่รับทราบ");
    expect(STATUS_LABELS_TH.acknowledged).toBe("รับทราบแล้ว");
    expect(STATUS_LABELS_TH.resolved).toBe("ปิดเหตุแล้ว");
  });
});

describe("canShowAcknowledge", () => {
  it.each([
    ["admin", "open", true],
    ["operator", "open", true],
    ["field_officer", "open", true],
    ["viewer", "open", false],
    ["admin", "acknowledged", false],
    ["operator", "acknowledged", false],
    ["field_officer", "acknowledged", false],
    ["admin", "resolved", false],
    ["operator", "resolved", false],
    ["field_officer", "resolved", false],
    ["viewer", "resolved", false],
  ] as const)("role=%s status=%s -> %s", (role, status, expected) => {
    expect(canShowAcknowledge(role, status)).toBe(expected);
  });
});

describe("canShowResolve", () => {
  it.each([
    ["admin", "open", true],
    ["operator", "open", true],
    ["field_officer", "open", false],
    ["viewer", "open", false],
    ["admin", "acknowledged", true],
    ["operator", "acknowledged", true],
    ["field_officer", "acknowledged", false],
    ["viewer", "acknowledged", false],
    ["admin", "resolved", false],
    ["operator", "resolved", false],
    ["field_officer", "resolved", false],
    ["viewer", "resolved", false],
  ] as const)("role=%s status=%s -> %s", (role, status, expected) => {
    expect(canShowResolve(role, status)).toBe(expected);
  });
});
