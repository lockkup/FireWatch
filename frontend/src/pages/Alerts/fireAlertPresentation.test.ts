import { describe, expect, it } from "vitest";

import {
  SEVERITY_LABELS_TH,
  STATUS_LABELS_TH,
  VERIFICATION_OBSERVATION_METHOD_LABELS_TH,
  VERIFICATION_OUTCOME_LABELS_TH,
  VERIFICATION_REVIEW_STATUS_LABELS_TH,
  canShowAcknowledge,
  canShowResolve,
  canSubmitNewVerification,
  canSubmitVerification,
  canReviewVerification,
  getVerificationTrainingLabelText,
} from "./fireAlertPresentation";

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

describe("verification labels", () => {
  it("has the exact required Thai outcome/method/status labels", () => {
    expect(VERIFICATION_OUTCOME_LABELS_TH.confirmed_fire).toBe("ยืนยันว่าเกิดไฟ");
    expect(VERIFICATION_OUTCOME_LABELS_TH.no_fire).toBe("ยืนยันว่าไม่เกิดไฟ");
    expect(VERIFICATION_OUTCOME_LABELS_TH.inconclusive).toBe("ยังสรุปไม่ได้");
    expect(VERIFICATION_OBSERVATION_METHOD_LABELS_TH.field_visit).toBe("ตรวจสอบในพื้นที่");
    expect(VERIFICATION_OBSERVATION_METHOD_LABELS_TH.phone_report).toBe("รายงานทางโทรศัพท์");
    expect(VERIFICATION_OBSERVATION_METHOD_LABELS_TH.remote_review).toBe("ตรวจสอบจากระยะไกล");
    expect(VERIFICATION_OBSERVATION_METHOD_LABELS_TH.other).toBe("วิธีอื่น");
    expect(VERIFICATION_REVIEW_STATUS_LABELS_TH.pending_review).toBe("รอตรวจสอบ");
    expect(VERIFICATION_REVIEW_STATUS_LABELS_TH.approved).toBe("อนุมัติแล้ว");
    expect(VERIFICATION_REVIEW_STATUS_LABELS_TH.rejected).toBe("ไม่อนุมัติ");
  });
});

describe("getVerificationTrainingLabelText", () => {
  it("returns the positive/negative label text when supplied", () => {
    expect(getVerificationTrainingLabelText("positive")).toBe("ใช้เป็นข้อมูลยืนยันว่าเกิดไฟได้");
    expect(getVerificationTrainingLabelText("negative")).toBe("ใช้เป็นข้อมูลยืนยันว่าไม่เกิดไฟได้");
  });

  it("returns the not-eligible text for null", () => {
    expect(getVerificationTrainingLabelText(null)).toBe("ยังไม่ใช้เป็นข้อมูลฝึก AI");
  });
});

describe("canSubmitVerification / canReviewVerification", () => {
  it.each([
    ["admin", true],
    ["operator", true],
    ["field_officer", true],
    ["viewer", false],
  ] as const)("role=%s -> canSubmitVerification=%s", (role, expected) => {
    expect(canSubmitVerification(role)).toBe(expected);
  });

  it.each([
    ["admin", true],
    ["operator", true],
    ["field_officer", false],
    ["viewer", false],
  ] as const)("role=%s -> canReviewVerification=%s", (role, expected) => {
    expect(canReviewVerification(role)).toBe(expected);
  });
});

describe("canSubmitNewVerification", () => {
  it("allows a new submission when there is no history", () => {
    expect(canSubmitNewVerification([])).toBe(true);
  });

  it("allows a new submission when every record is rejected", () => {
    expect(
      canSubmitNewVerification([{ review_status: "rejected" }, { review_status: "rejected" }]),
    ).toBe(true);
  });

  it("blocks a new submission when a pending_review record exists", () => {
    expect(
      canSubmitNewVerification([{ review_status: "rejected" }, { review_status: "pending_review" }]),
    ).toBe(false);
  });

  it("blocks a new submission when an approved record exists", () => {
    expect(canSubmitNewVerification([{ review_status: "approved" }])).toBe(false);
  });
});
