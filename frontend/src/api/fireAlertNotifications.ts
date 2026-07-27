/**
 * Typed client for the committed Phase 4B Fire Alert notification
 * endpoints (backend/app/api/endpoints/fire_alerts.py, backend/app/
 * schemas/fire_alert.py). Uses exactly the three committed endpoints --
 * nothing invented, nothing duplicated from ./client.ts (which owns
 * credentials/CSRF/error handling).
 */
import { apiRequest } from "./client";
import type { FireAlert } from "./fireAlerts";

/** Matches backend FireAlertSummaryResponse exactly. */
export interface FireAlertSummary {
  unseen_count: number;
  active_count: number;
  open_count: number;
  critical_open_count: number;
  latest_alert_id: number | null;
  last_changed_at: string | null;
  last_seen_alert_id: number | null;
}

/** Matches backend FireAlertUpdatesResponse exactly. */
export interface FireAlertUpdatesPage {
  items: FireAlert[];
  next_after_alert_id: number;
  has_more: boolean;
}

export function getFireAlertSummary(signal?: AbortSignal): Promise<FireAlertSummary> {
  return apiRequest<FireAlertSummary>("/fire-alerts/summary", { signal });
}

export function listFireAlertUpdates(
  afterAlertId: number,
  limit: number,
  signal?: AbortSignal,
): Promise<FireAlertUpdatesPage> {
  const search = new URLSearchParams({
    after_alert_id: String(afterAlertId),
    limit: String(limit),
  });
  return apiRequest<FireAlertUpdatesPage>(`/fire-alerts/updates?${search.toString()}`, { signal });
}

export function markFireAlertsSeen(throughAlertId: number): Promise<FireAlertSummary> {
  return apiRequest<FireAlertSummary>("/fire-alerts/seen", {
    method: "POST",
    body: { through_alert_id: throughAlertId },
  });
}
