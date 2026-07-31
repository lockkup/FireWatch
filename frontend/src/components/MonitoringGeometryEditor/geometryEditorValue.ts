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
