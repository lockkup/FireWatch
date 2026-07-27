/**
 * Typed client for the committed Phase 2.7B Monitoring Zone management
 * API (backend/app/api/endpoints/monitoring_zones.py, backend/app/
 * schemas/monitoring_zone.py). Uses exactly the five committed endpoints
 * and exactly the committed field set for each geometry_type -- "point"
 * is deliberately not a geometry_type here, matching the backend
 * (MONITORING_ZONE_GEOMETRY_TYPES = ("polygon", "circle", "line")).
 *
 * This module never computes distances, containment, or risk scores --
 * geojson/center/radius/buffer are passed through exactly as entered,
 * and the backend (zone_classification_service) remains the sole
 * authority on geometry validity.
 */
import { apiRequest } from "./client";

export type MonitoringZoneGeometryType = "polygon" | "circle" | "line";

/** Matches backend MonitoringZoneResponse exactly. */
export interface MonitoringZone {
  zone_id: number;
  monitoring_area_id: number;
  area_type_id: number;
  zone_name: string;
  geometry_type: string;
  geometry_geojson: Record<string, unknown>;
  geometry_version: string;
  center_latitude: number;
  center_longitude: number;
  radius_meter: number | null;
  buffer_meter: number | null;
  risk_score_adjustment: number;
  priority: number;
  alert_action: string | null;
  is_active: boolean;
  created_at: string;
  updated_at: string;
}

export interface ListMonitoringZonesParams {
  skip?: number;
  limit?: number;
  monitoring_area_id?: number;
  area_type_id?: number;
  is_active?: boolean;
}

interface MonitoringZoneCommonPayload {
  area_type_id: number;
  zone_name: string;
  risk_score_adjustment: number;
  priority: number;
  alert_action: string | null;
  is_active: boolean;
}

/** Exactly the three committed geometry shapes -- matches
 * MonitoringZoneBase's `_validate_shape_specific_fields` cross-field
 * rule on the backend (each shape accepts only its own fields). */
export type MonitoringZoneGeometryPayload =
  | { geometry_type: "polygon"; geojson: Record<string, unknown> }
  | { geometry_type: "circle"; center_latitude: number; center_longitude: number; radius_meter: number }
  | { geometry_type: "line"; geojson: Record<string, unknown>; buffer_meter: number };

/** Matches backend MonitoringZoneCreate exactly. */
export type MonitoringZoneCreatePayload = MonitoringZoneCommonPayload & {
  monitoring_area_id: number;
} & MonitoringZoneGeometryPayload;

/** Partial update -- matches backend MonitoringZoneUpdate's flat field
 * set exactly (monitoring_area_id is deliberately not updatable, same
 * as the backend schema). Only include a key the caller actually
 * changed; `alert_action: null` is a meaningful, explicit "clear this
 * field" request (the one field where the backend column is nullable),
 * distinct from omitting the key entirely (leave unchanged). */
export interface MonitoringZoneUpdatePayload {
  area_type_id?: number;
  zone_name?: string;
  geometry_type?: MonitoringZoneGeometryType;
  geojson?: Record<string, unknown>;
  center_latitude?: number;
  center_longitude?: number;
  radius_meter?: number;
  buffer_meter?: number;
  risk_score_adjustment?: number;
  priority?: number;
  alert_action?: string | null;
  is_active?: boolean;
}

function buildMonitoringZoneQuery(params: ListMonitoringZonesParams): string {
  const search = new URLSearchParams();
  for (const [key, value] of Object.entries(params)) {
    if (value === undefined) {
      continue;
    }
    search.set(key, String(value));
  }
  const serialized = search.toString();
  return serialized ? `?${serialized}` : "";
}

export function listMonitoringZones(
  params: ListMonitoringZonesParams = {},
  signal?: AbortSignal,
): Promise<MonitoringZone[]> {
  return apiRequest<MonitoringZone[]>(`/monitoring-zones${buildMonitoringZoneQuery(params)}`, { signal });
}

export function getMonitoringZone(zoneId: number, signal?: AbortSignal): Promise<MonitoringZone> {
  return apiRequest<MonitoringZone>(`/monitoring-zones/${zoneId}`, { signal });
}

export function createMonitoringZone(payload: MonitoringZoneCreatePayload): Promise<MonitoringZone> {
  return apiRequest<MonitoringZone>("/monitoring-zones", { method: "POST", body: payload });
}

export function updateMonitoringZone(
  zoneId: number,
  payload: MonitoringZoneUpdatePayload,
): Promise<MonitoringZone> {
  return apiRequest<MonitoringZone>(`/monitoring-zones/${zoneId}`, { method: "PUT", body: payload });
}

/** DELETE here is a soft deactivate (is_active = false) on the backend --
 * never a hard delete. Resolves with no value on the committed HTTP 204. */
export function deactivateMonitoringZone(zoneId: number): Promise<void> {
  return apiRequest<void>(`/monitoring-zones/${zoneId}`, { method: "DELETE" });
}
