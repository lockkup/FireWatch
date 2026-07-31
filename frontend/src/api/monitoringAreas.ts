/**
 * Typed client for the committed Phase 2.5 Monitoring Area management API
 * (backend/app/api/endpoints/monitoring_areas.py, backend/app/schemas/
 * monitoring_area.py). Uses exactly the five committed endpoints and
 * exactly the committed field set -- boundary_geojson is read-only here
 * (never accepted by Create/Update, matching the backend schema exactly)
 * since polygon-boundary data belongs to the separate Phase 2.6
 * boundary-import process, not this management API.
 */
import { apiRequest } from "./client";

/** Matches backend MonitoringAreaResponse exactly. boundary_source/
 * boundary_version added in Phase 6.1E-R3 alongside the dedicated
 * boundary editor -- still read-only here, never accepted by
 * MonitoringAreaCreatePayload/MonitoringAreaUpdatePayload. */
export interface MonitoringArea {
  monitoring_area_id: number;
  area_code: string;
  area_name: string;
  province_name: string;
  district_name: string;
  buffer_meter: number;
  is_active: boolean;
  boundary_geojson: Record<string, unknown> | null;
  boundary_source: string | null;
  boundary_version: string | null;
  created_at: string;
  updated_at: string;
}

export interface ListMonitoringAreasParams {
  skip?: number;
  limit?: number;
}

/** Matches backend MonitoringAreaCreate exactly -- no extra fields, no
 * boundary fields (the backend schema forbids both). */
export interface MonitoringAreaCreatePayload {
  area_code: string;
  area_name: string;
  province_name: string;
  district_name: string;
  buffer_meter: number;
  is_active: boolean;
}

/** Partial update -- only include a key when the caller actually changed
 * it. The backend rejects both an empty update and any unknown key. */
export type MonitoringAreaUpdatePayload = Partial<MonitoringAreaCreatePayload>;

export function listMonitoringAreas(
  params: ListMonitoringAreasParams = {},
  signal?: AbortSignal,
): Promise<MonitoringArea[]> {
  const search = new URLSearchParams();
  if (params.skip !== undefined) {
    search.set("skip", String(params.skip));
  }
  if (params.limit !== undefined) {
    search.set("limit", String(params.limit));
  }
  const serialized = search.toString();
  return apiRequest<MonitoringArea[]>(`/monitoring-areas${serialized ? `?${serialized}` : ""}`, { signal });
}

export function getMonitoringArea(monitoringAreaId: number, signal?: AbortSignal): Promise<MonitoringArea> {
  return apiRequest<MonitoringArea>(`/monitoring-areas/${monitoringAreaId}`, { signal });
}

export function createMonitoringArea(payload: MonitoringAreaCreatePayload): Promise<MonitoringArea> {
  return apiRequest<MonitoringArea>("/monitoring-areas", { method: "POST", body: payload });
}

export function updateMonitoringArea(
  monitoringAreaId: number,
  payload: MonitoringAreaUpdatePayload,
): Promise<MonitoringArea> {
  return apiRequest<MonitoringArea>(`/monitoring-areas/${monitoringAreaId}`, { method: "PUT", body: payload });
}

/** DELETE here is a soft deactivate (is_active = false) on the backend --
 * never a hard delete. Resolves with no value on the committed HTTP 204. */
export function deactivateMonitoringArea(monitoringAreaId: number): Promise<void> {
  return apiRequest<void>(`/monitoring-areas/${monitoringAreaId}`, { method: "DELETE" });
}

/** Matches backend MonitoringAreaBoundaryUpdate exactly (Phase 6.1E-R3)
 * -- geojson is required, expected_boundary_version is the optimistic-
 * concurrency token from the last-loaded MonitoringArea.boundary_version
 * (null when no boundary exists yet). boundary_source is never sent --
 * the backend always stores the fixed "interactive_editor" source. */
export interface MonitoringAreaBoundaryUpdatePayload {
  geojson: Record<string, unknown>;
  expected_boundary_version: string | null;
}

export function updateMonitoringAreaBoundary(
  monitoringAreaId: number,
  payload: MonitoringAreaBoundaryUpdatePayload,
): Promise<MonitoringArea> {
  return apiRequest<MonitoringArea>(`/monitoring-areas/${monitoringAreaId}/boundary`, {
    method: "PUT",
    body: payload,
  });
}
