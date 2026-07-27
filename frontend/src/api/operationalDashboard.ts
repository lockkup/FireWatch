/**
 * Typed client for the committed Phase 4C operational dashboard endpoint
 * (backend/app/api/endpoints/operations.py, backend/app/schemas/
 * operational_dashboard.py). Uses exactly the one committed endpoint --
 * nothing invented, nothing duplicated from ./client.ts (which owns
 * credentials/CSRF/error handling) or ./fireAlertNotifications.ts
 * (whose FireAlertSummary type is reused unchanged below, never
 * redefined).
 */
import { apiRequest } from "./client";
import type { FireAlert } from "./fireAlerts";
import type { FireAlertSummary } from "./fireAlertNotifications";

export interface FireAlertSeverityBreakdown {
  low: number;
  watch: number;
  medium: number;
  high: number;
  critical: number;
}

export interface FireAlertStatusBreakdown {
  open: number;
  acknowledged: number;
  resolved: number;
}

/** Matches backend ProviderSyncStatusSummary exactly. */
export interface ProviderSyncStatusSummary {
  provider: string;
  is_enabled: boolean;
  is_running: boolean;
  last_status: string;
  consecutive_failures: number;
  last_attempt_at: string | null;
  last_success_at: string | null;
  next_scheduled_at: string | null;
  needs_attention: boolean;
}

/** Matches backend WorkerStatusSummary exactly -- used for both
 * risk_evaluation_worker_status and alert_generation_worker_status. */
export interface WorkerStatusSummary {
  worker_name: string;
  is_enabled: boolean;
  is_running: boolean;
  last_status: string;
  consecutive_failures: number;
  last_attempt_at: string | null;
  last_success_at: string | null;
  next_scheduled_at: string | null;
  heartbeat_at: string | null;
  needs_attention: boolean;
}

/** Matches backend OperationalDashboardResponse exactly. */
export interface OperationalDashboard {
  generated_at_utc: string;
  alert_summary: FireAlertSummary;
  active_alerts_by_severity: FireAlertSeverityBreakdown;
  alerts_by_status: FireAlertStatusBreakdown;
  recent_alerts: FireAlert[];
  provider_sync_statuses: ProviderSyncStatusSummary[];
  risk_evaluation_worker_status: WorkerStatusSummary | null;
  alert_generation_worker_status: WorkerStatusSummary | null;
}

export function getOperationalDashboard(signal?: AbortSignal): Promise<OperationalDashboard> {
  return apiRequest<OperationalDashboard>("/operations/dashboard", { signal });
}
