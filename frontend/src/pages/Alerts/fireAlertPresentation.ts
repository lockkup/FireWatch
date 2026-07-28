import type { FireAlertSeverity, FireAlertStatus } from "../../api/fireAlerts";
import type { Role } from "../../api/auth";
import type {
  FireAlertVerificationObservationMethod,
  FireAlertVerificationOutcome,
  FireAlertVerificationReviewStatus,
  FireAlertVerificationTrainingLabel,
} from "../../api/fireAlertVerifications";

export const SEVERITY_LABELS_TH: Record<FireAlertSeverity, string> = {
  high: "สูง",
  critical: "วิกฤต",
};

export const STATUS_LABELS_TH: Record<FireAlertStatus, string> = {
  open: "ยังไม่รับทราบ",
  acknowledged: "รับทราบแล้ว",
  resolved: "ปิดเหตุแล้ว",
};

export const SEVERITY_FILTER_OPTIONS: Array<{ value: FireAlertSeverity | ""; label: string }> = [
  { value: "", label: "ทุกระดับ" },
  { value: "high", label: SEVERITY_LABELS_TH.high },
  { value: "critical", label: SEVERITY_LABELS_TH.critical },
];

export const STATUS_FILTER_OPTIONS: Array<{ value: FireAlertStatus | ""; label: string }> = [
  { value: "", label: "ทุกสถานะ" },
  { value: "open", label: STATUS_LABELS_TH.open },
  { value: "acknowledged", label: STATUS_LABELS_TH.acknowledged },
  { value: "resolved", label: STATUS_LABELS_TH.resolved },
];

/** Role/status visibility matrix approved for Phase 4A section 7 --
 * presentation only. The backend (require_role in
 * backend/app/api/endpoints/fire_alerts.py) is the sole authority; these
 * functions only decide whether a button is worth showing. */
export function canShowAcknowledge(role: Role, status: FireAlertStatus): boolean {
  return status === "open" && (role === "admin" || role === "operator" || role === "field_officer");
}

export function canShowResolve(role: Role, status: FireAlertStatus): boolean {
  return (status === "open" || status === "acknowledged") && (role === "admin" || role === "operator");
}

// ---- Phase 4F2: Field Verification presentation ---------------------------
//
// Same "presentation only, backend is the sole authority" caveat as the
// acknowledge/resolve matrix above -- see backend/app/api/endpoints/
// fire_alerts.py _VERIFICATION_SUBMIT_ROLES/_VERIFICATION_REVIEW_ROLES.

export const VERIFICATION_OUTCOME_LABELS_TH: Record<FireAlertVerificationOutcome, string> = {
  confirmed_fire: "ยืนยันว่าเกิดไฟ",
  no_fire: "ยืนยันว่าไม่เกิดไฟ",
  inconclusive: "ยังสรุปไม่ได้",
};

export const VERIFICATION_OBSERVATION_METHOD_LABELS_TH: Record<
  FireAlertVerificationObservationMethod,
  string
> = {
  field_visit: "ตรวจสอบในพื้นที่",
  phone_report: "รายงานทางโทรศัพท์",
  remote_review: "ตรวจสอบจากระยะไกล",
  other: "วิธีอื่น",
};

export const VERIFICATION_REVIEW_STATUS_LABELS_TH: Record<FireAlertVerificationReviewStatus, string> = {
  pending_review: "รอตรวจสอบ",
  approved: "อนุมัติแล้ว",
  rejected: "ไม่อนุมัติ",
};

export const VERIFICATION_TRAINING_LABEL_LABELS_TH: Record<FireAlertVerificationTrainingLabel, string> = {
  positive: "ใช้เป็นข้อมูลยืนยันว่าเกิดไฟได้",
  negative: "ใช้เป็นข้อมูลยืนยันว่าไม่เกิดไฟได้",
};

export const VERIFICATION_TRAINING_LABEL_NOT_ELIGIBLE_TH = "ยังไม่ใช้เป็นข้อมูลฝึก AI";

export function getVerificationTrainingLabelText(
  trainingLabel: FireAlertVerificationTrainingLabel | null,
): string {
  if (trainingLabel === null) {
    return VERIFICATION_TRAINING_LABEL_NOT_ELIGIBLE_TH;
  }
  return VERIFICATION_TRAINING_LABEL_LABELS_TH[trainingLabel];
}

/** admin/operator/field_officer may submit a new verification; viewer
 * may not -- matches backend _VERIFICATION_SUBMIT_ROLES exactly. */
export function canSubmitVerification(role: Role): boolean {
  return role === "admin" || role === "operator" || role === "field_officer";
}

/** admin/operator may approve/reject; field_officer and viewer may not --
 * matches backend _VERIFICATION_REVIEW_ROLES exactly. */
export function canReviewVerification(role: Role): boolean {
  return role === "admin" || role === "operator";
}

/** A new submission is allowed only when there is no verification yet,
 * or every existing record is rejected -- a pending_review or approved
 * record blocks a new submission (Phase 4F2 section H). */
export function canSubmitNewVerification(
  history: ReadonlyArray<{ review_status: FireAlertVerificationReviewStatus }>,
): boolean {
  return !history.some((entry) => entry.review_status !== "rejected");
}
