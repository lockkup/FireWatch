import type { FireAlertSeverity, FireAlertStatus } from "../../api/fireAlerts";
import type { Role } from "../../api/auth";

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
