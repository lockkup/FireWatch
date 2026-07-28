/**
 * Typed client for the committed Phase 4E operational map endpoint
 * (backend/app/api/endpoints/operations.py GET /operations/map,
 * backend/app/schemas/operational_map.py). Read-only -- only ever issues
 * GET /operations/map, never a mutation. Uses the shared apiRequest
 * client for credentials/CSRF/error handling exactly like
 * ./operationalDashboard.ts; no direct fetch(), no mock fallback.
 */
import { apiRequest } from "./client";

/** Matches backend OperationalMapArea exactly. */
export interface OperationalMapArea {
  monitoring_area_id: number;
  area_code: string;
  area_name: string;
  province_name: string;
  district_name: string;
  boundary_geojson: Record<string, unknown> | null;
  boundary_source: string | null;
  boundary_version: string | null;
  is_active: boolean;
}

/** Matches backend OperationalMapZone exactly. */
export interface OperationalMapZone {
  zone_id: number;
  monitoring_area_id: number;
  area_type_id: number;
  zone_name: string;
  geometry_type: string;
  geometry_geojson: Record<string, unknown>;
  center_latitude: number;
  center_longitude: number;
  radius_meter: number | null;
  buffer_meter: number | null;
  risk_score_adjustment: number;
  is_active: boolean;
}

/** Matches backend OperationalMapEvent exactly. */
export interface OperationalMapEvent {
  risk_evaluation_id: number;
  hotspot_id: number;
  monitoring_area_id: number;
  zone_id: number;
  latitude: number;
  longitude: number;
  detected_at_utc: string;
  risk_level: string;
  final_score: number;
  evaluation_status: string;
  policy_version: string;
  alert_id: number | null;
  alert_status: string | null;
  alert_severity: string | null;
}

/** Matches backend OperationalMapResponse exactly. */
export interface OperationalMap {
  generated_at_utc: string;
  monitoring_areas: OperationalMapArea[];
  monitoring_zones: OperationalMapZone[];
  events: OperationalMapEvent[];
  configuration_error_count: number;
  truncated: boolean;
}

export interface GetOperationalMapParams {
  monitoring_area_id?: number;
  risk_level?: string;
  alert_status?: string;
  alert_only?: boolean;
  detected_from?: string;
  detected_to?: string;
  limit?: number;
}

export function getOperationalMap(
  params: GetOperationalMapParams = {},
  signal?: AbortSignal,
): Promise<OperationalMap> {
  const search = new URLSearchParams();
  if (params.monitoring_area_id !== undefined) {
    search.set("monitoring_area_id", String(params.monitoring_area_id));
  }
  if (params.risk_level !== undefined) {
    search.set("risk_level", params.risk_level);
  }
  if (params.alert_status !== undefined) {
    search.set("alert_status", params.alert_status);
  }
  if (params.alert_only !== undefined) {
    search.set("alert_only", String(params.alert_only));
  }
  if (params.detected_from !== undefined) {
    search.set("detected_from", params.detected_from);
  }
  if (params.detected_to !== undefined) {
    search.set("detected_to", params.detected_to);
  }
  if (params.limit !== undefined) {
    search.set("limit", String(params.limit));
  }
  const serialized = search.toString();
  return apiRequest<OperationalMap>(`/operations/map${serialized ? `?${serialized}` : ""}`, { signal });
}
