/**
 * Typed client for the committed Phase 3D Fire Alert API (backend/app/
 * api/endpoints/fire_alerts.py, backend/app/schemas/fire_alert.py). Uses
 * exactly the four committed endpoints and exactly the committed query
 * parameter names -- nothing invented, nothing duplicated from
 * ./client.ts (which owns credentials/CSRF/error handling).
 */
import { apiRequest } from "./client";

export type FireAlertStatus = "open" | "acknowledged" | "resolved";
export type FireAlertSeverity = "high" | "critical";

/** Matches backend FireAlertResponse exactly (app/schemas/fire_alert.py). */
export interface FireAlert {
  alert_id: number;
  risk_evaluation_id: number;
  hotspot_id: number;
  monitoring_area_id: number | null;
  zone_id: number | null;
  alert_type: string;
  severity: FireAlertSeverity;
  risk_score: number;
  alert_status: FireAlertStatus;
  generation_policy_version: string;
  created_at: string;
  updated_at: string;
  acknowledged_at: string | null;
  acknowledged_by: number | null;
  resolved_at: string | null;
  resolved_by: number | null;
}

/** Matches backend FireAlertContext exactly. */
export interface FireAlertContext {
  detected_at_utc: string;
  latitude: number;
  longitude: number;
  monitoring_area_name: string | null;
  zone_name: string | null;
  reason_codes: unknown[];
  contributions: unknown[];
}

/** Matches backend FireAlertDetailResponse exactly. */
export interface FireAlertDetail extends FireAlert {
  context: FireAlertContext | null;
}

/** Exactly the committed, additive GET /fire-alerts query parameters. */
export interface ListFireAlertsParams {
  alert_status?: FireAlertStatus;
  severity?: FireAlertSeverity;
  monitoring_area_id?: number;
  zone_id?: number;
  hotspot_id?: number;
  created_from?: string;
  created_to?: string;
  skip?: number;
  limit?: number;
}

/** Serializes only explicitly-supplied, non-empty values -- an
 * undefined, null, or empty-string filter is never sent, matching the
 * backend's "apply filters only when explicitly supplied" contract. */
export function buildFireAlertQuery(params: ListFireAlertsParams): string {
  const search = new URLSearchParams();
  for (const [key, value] of Object.entries(params)) {
    if (value === undefined || value === null || value === "") {
      continue;
    }
    search.set(key, String(value));
  }
  const serialized = search.toString();
  return serialized ? `?${serialized}` : "";
}

export function listFireAlerts(
  params: ListFireAlertsParams = {},
  signal?: AbortSignal,
): Promise<FireAlert[]> {
  return apiRequest<FireAlert[]>(`/fire-alerts${buildFireAlertQuery(params)}`, { signal });
}

export function getFireAlert(alertId: number, signal?: AbortSignal): Promise<FireAlertDetail> {
  return apiRequest<FireAlertDetail>(`/fire-alerts/${alertId}`, { signal });
}

export function acknowledgeFireAlert(alertId: number): Promise<FireAlert> {
  return apiRequest<FireAlert>(`/fire-alerts/${alertId}/acknowledge`, { method: "POST" });
}

export function resolveFireAlert(alertId: number): Promise<FireAlert> {
  return apiRequest<FireAlert>(`/fire-alerts/${alertId}/resolve`, { method: "POST" });
}
