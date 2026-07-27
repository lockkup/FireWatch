import { describe, expect, it } from "vitest";

import { getReasonCodeLabel } from "./reasonCodeLabels";

describe("getReasonCodeLabel", () => {
  it("returns a friendly Thai label for a documented reason code", () => {
    expect(getReasonCodeLabel("base_area_type_score_applied")).toBe("ใช้คะแนนพื้นฐานตามประเภทพื้นที่");
    expect(getReasonCodeLabel("monitoring_zone_adjustment_applied")).toBe("ปรับคะแนนตามเขตพื้นที่เฝ้าระวัง");
  });

  it("falls back to the raw code for an unknown/undocumented code", () => {
    expect(getReasonCodeLabel("some_future_unknown_code")).toBe("some_future_unknown_code");
  });
});
