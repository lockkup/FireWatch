import type { Role } from "../../api/auth";
import type { MonitoringZoneGeometryType } from "../../api/monitoringZones";

/** Every monitoring-area/monitoring-zone/area-type endpoint (including
 * plain reads) requires admin or operator on the committed backend --
 * field_officer and viewer are denied even GET access (see
 * backend/app/api/endpoints/monitoring_areas.py, monitoring_zones.py,
 * area_types.py `_ALLOWED_ROLES = ("admin", "operator")`). Unlike the
 * fire-alert pages (where all four roles can read, and only mutation
 * differs by role), Phase 4D's monitoring pages are all-or-nothing per
 * role: a role that can view them can also manage them, and a role that
 * cannot is denied at the API before any page content would appear.
 * This is the sole authority the frontend mirrors -- it never grants
 * more than the backend does. */
export function canAccessMonitoring(role: Role): boolean {
  return role === "admin" || role === "operator";
}

export const GEOMETRY_TYPE_LABELS_TH: Record<MonitoringZoneGeometryType, string> = {
  polygon: "รูปหลายเหลี่ยม (Polygon)",
  circle: "วงกลม (จุดศูนย์กลาง + รัศมี)",
  line: "เส้นแนว + ระยะกันชน (Buffer)",
};

export const GEOMETRY_TYPE_OPTIONS: Array<{ value: MonitoringZoneGeometryType; label: string }> = [
  { value: "polygon", label: GEOMETRY_TYPE_LABELS_TH.polygon },
  { value: "circle", label: GEOMETRY_TYPE_LABELS_TH.circle },
  { value: "line", label: GEOMETRY_TYPE_LABELS_TH.line },
];
