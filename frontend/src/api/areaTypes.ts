/**
 * Typed client for the committed Phase 2.5 Area Type read API
 * (backend/app/api/endpoints/area_types.py, backend/app/schemas/
 * area_type.py). Phase 4D only reads area types (to populate the zone
 * form's area-type choices) -- area-type CRUD is explicitly out of
 * scope, so no create/update/deactivate functions exist here.
 */
import { apiRequest } from "./client";

/** Matches backend AreaTypeResponse exactly. */
export interface AreaType {
  area_type_id: number;
  type_code: string;
  type_name: string;
  description: string | null;
  map_color: string | null;
  default_risk_score: number;
  default_alert_action: string | null;
  is_active: boolean;
  created_at: string;
  updated_at: string;
}

export interface ListAreaTypesParams {
  skip?: number;
  limit?: number;
}

/** GET /area-types -- the committed endpoint returns both active and
 * inactive rows (no is_active filter exists on this endpoint); callers
 * that need only active choices (e.g. the zone form) filter client-side. */
export function listAreaTypes(params: ListAreaTypesParams = {}, signal?: AbortSignal): Promise<AreaType[]> {
  const search = new URLSearchParams();
  if (params.skip !== undefined) {
    search.set("skip", String(params.skip));
  }
  if (params.limit !== undefined) {
    search.set("limit", String(params.limit));
  }
  const serialized = search.toString();
  return apiRequest<AreaType[]>(`/area-types${serialized ? `?${serialized}` : ""}`, { signal });
}
