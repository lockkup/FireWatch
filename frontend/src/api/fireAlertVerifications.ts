/**
 * Typed client for the committed Phase 4F1 Fire Alert Verification API
 * (backend/app/api/endpoints/fire_alerts.py, backend/app/schemas/
 * fire_alert_verification.py, backend/app/core/constants.py). Uses
 * exactly the four committed endpoints -- nothing invented, nothing
 * duplicated from ./client.ts (which owns credentials/CSRF/error
 * handling/API base resolution).
 *
 * A verification is a human observation submitted against an existing
 * fire_alert row -- entirely separate from fire_alert.alert_status and
 * its Phase 3D acknowledge/resolve lifecycle (see ./fireAlerts.ts).
 */
import { apiRequest } from "./client";

export type FireAlertVerificationOutcome = "confirmed_fire" | "no_fire" | "inconclusive";
export type FireAlertVerificationObservationMethod =
  | "field_visit"
  | "phone_report"
  | "remote_review"
  | "other";
export type FireAlertVerificationReviewStatus = "pending_review" | "approved" | "rejected";
export type FireAlertVerificationTrainingLabel = "positive" | "negative";

/** Matches backend FireAlertVerificationResponse exactly (app/schemas/
 * fire_alert_verification.py) -- including the two derived, never-
 * persisted training_label_eligible/training_label fields. */
export interface FireAlertVerification {
  verification_id: number;
  alert_id: number;
  outcome: FireAlertVerificationOutcome;
  observation_method: FireAlertVerificationObservationMethod;
  observed_at_utc: string;
  verification_note: string | null;
  review_status: FireAlertVerificationReviewStatus;
  submitted_by: number;
  submitted_at: string;
  reviewed_by: number | null;
  reviewed_at: string | null;
  review_note: string | null;
  training_label_eligible: boolean;
  training_label: FireAlertVerificationTrainingLabel | null;
  created_at: string;
  updated_at: string;
}

/** Matches backend FireAlertVerificationSubmitRequest exactly. */
export interface SubmitFireAlertVerificationRequest {
  outcome: FireAlertVerificationOutcome;
  observation_method: FireAlertVerificationObservationMethod;
  observed_at_utc: string;
  verification_note?: string | null;
}

/** Matches backend FireAlertVerificationApproveRequest exactly --
 * review_note is optional for approval. */
export interface ApproveFireAlertVerificationRequest {
  review_note?: string | null;
}

/** Matches backend FireAlertVerificationRejectRequest exactly --
 * review_note is required and must be nonblank. */
export interface RejectFireAlertVerificationRequest {
  review_note: string;
}

export function listFireAlertVerifications(
  alertId: number,
  signal?: AbortSignal,
): Promise<FireAlertVerification[]> {
  return apiRequest<FireAlertVerification[]>(`/fire-alerts/${alertId}/verifications`, { signal });
}

export function submitFireAlertVerification(
  alertId: number,
  payload: SubmitFireAlertVerificationRequest,
): Promise<FireAlertVerification> {
  return apiRequest<FireAlertVerification>(`/fire-alerts/${alertId}/verifications`, {
    method: "POST",
    body: payload,
  });
}

export function approveFireAlertVerification(
  alertId: number,
  verificationId: number,
  payload: ApproveFireAlertVerificationRequest = {},
): Promise<FireAlertVerification> {
  return apiRequest<FireAlertVerification>(
    `/fire-alerts/${alertId}/verifications/${verificationId}/approve`,
    { method: "POST", body: payload },
  );
}

export function rejectFireAlertVerification(
  alertId: number,
  verificationId: number,
  payload: RejectFireAlertVerificationRequest,
): Promise<FireAlertVerification> {
  return apiRequest<FireAlertVerification>(
    `/fire-alerts/${alertId}/verifications/${verificationId}/reject`,
    { method: "POST", body: payload },
  );
}
