import type { GeoJsonObject } from "geojson";

export type MonitoringGeometryEditorMode = "area_boundary" | "zone_polygon" | "zone_circle" | "zone_line";

/** One controlled draft value shape for every mode -- exactly the two
 * fields a given mode actually uses are non-null; the others stay
 * null. area_boundary/zone_polygon/zone_line use `geojson` only;
 * zone_circle uses the three latitude/longitude/radius fields only. */
export interface GeometryEditorValue {
  geojson: GeoJsonObject | null;
  centerLatitude: number | null;
  centerLongitude: number | null;
  radiusMeter: number | null;
}

export const EMPTY_GEOMETRY_EDITOR_VALUE: GeometryEditorValue = {
  geojson: null,
  centerLatitude: null,
  centerLongitude: null,
  radiusMeter: null,
};

/** Whether the shared editor currently has an unconfirmed Leaflet Draw
 * gesture in progress (Phase 6.1E-R3F2). "idle" is the only state in
 * which the drawn/edited geometry on screen is guaranteed to match the
 * last value this editor emitted via onChange -- while "drawing" or
 * "editing", the visible shape may differ from what a parent page would
 * persist, so callers must not treat it as a safe-to-save draft. This
 * editor never exposes a "deleting" state: every caller configures
 * Leaflet Draw's edit control with `remove: false`. */
export type GeometryEditorInteractionState = "idle" | "drawing" | "editing";

/** Shared instruction shown by both MonitoringAreaBoundaryEditPage and
 * MonitoringZoneFormPage while interaction state is not "idle" (Phase
 * 6.1E-R3F2 section H.2/I.2 require the same wording in both places). */
export const GEOMETRY_EDITOR_ACTIVE_INTERACTION_MESSAGE =
  "กำลังแก้ไขรูปทรง กรุณากด ‘ยืนยันการแก้ไข’ บนแผนที่ก่อน";
