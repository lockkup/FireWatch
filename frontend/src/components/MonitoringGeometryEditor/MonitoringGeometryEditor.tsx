import type { GeoJsonObject } from "geojson";
import L from "leaflet";
import "leaflet-draw";
import { useEffect, useRef } from "react";
import { MapContainer, TileLayer, useMap } from "react-leaflet";

import {
  EMPTY_GEOMETRY_EDITOR_VALUE,
  type GeometryEditorInteractionState,
  type GeometryEditorValue,
  type MonitoringGeometryEditorMode,
} from "./geometryEditorValue";
import styles from "./MonitoringGeometryEditor.module.css";

// Same OpenStreetMap tile source already used by OperationsMapView and
// MonitoringGeometryPreview -- reused here, not a new external provider.
const TILE_URL = "https://tile.openstreetmap.org/{z}/{x}/{y}.png";
const TILE_ATTRIBUTION = "© OpenStreetMap contributors";
const DEFAULT_CENTER: [number, number] = [19.56, 101.07];
const DEFAULT_ZOOM = 11;

export type { GeometryEditorInteractionState, GeometryEditorValue, MonitoringGeometryEditorMode };

// Leaflet.draw's built-in edit-toolbar action buttons ("Save"/"Cancel")
// and the in-progress drawing "Cancel" action are English-only and read
// as an ambiguous second "Save" next to this app's own Thai page-level
// save button (Phase 6.1E-R3F2 -- see MonitoringAreaBoundaryEditPage's
// "บันทึกลงระบบ"). L.drawLocal is leaflet-draw's own supported
// localization contract (see @types/leaflet-draw
// Localization.DrawLocal); mutating its known properties once here, at
// module load and before any L.Control.Draw is ever constructed,
// relabels every editor instance deterministically without patching
// node_modules, adding a dependency, or touching rendered DOM text
// after the fact. Module evaluation happens exactly once per process,
// so repeated editor mounts/unmounts can never duplicate or corrupt
// this -- there is nothing mount-lifecycle-scoped about it.
L.drawLocal.edit.toolbar.actions.save.title = "ยืนยันการแก้ไข";
L.drawLocal.edit.toolbar.actions.save.text = "ยืนยันการแก้ไข";
L.drawLocal.edit.toolbar.actions.cancel.title = "ยกเลิกการแก้ไข";
L.drawLocal.edit.toolbar.actions.cancel.text = "ยกเลิกการแก้ไข";
L.drawLocal.draw.toolbar.actions.title = "ยกเลิกการวาด";
L.drawLocal.draw.toolbar.actions.text = "ยกเลิกการวาด";

function isEqualValue(a: GeometryEditorValue, b: GeometryEditorValue): boolean {
  return (
    JSON.stringify(a.geojson) === JSON.stringify(b.geojson) &&
    a.centerLatitude === b.centerLatitude &&
    a.centerLongitude === b.centerLongitude &&
    a.radiusMeter === b.radiusMeter
  );
}

/** Combines every Polygon layer currently in the feature group into
 * exactly one logical draft geometry -- a plain Polygon geometry when
 * there is one layer, a MultiPolygon geometry (never a
 * FeatureCollection, which the backend's boundary validator rejects
 * once it holds more than one usable feature) when there is more than
 * one, e.g. after loading an existing MultiPolygon boundary. Leaflet's
 * own toGeoJSON() always emits [longitude, latitude] -- never
 * reordered here. */
function featureGroupToPolygonGeometry(featureGroup: L.FeatureGroup): GeoJsonObject | null {
  const layers = featureGroup.getLayers() as L.Polygon[];
  if (layers.length === 0) {
    return null;
  }
  const rings = layers.map((layer) => (layer.toGeoJSON() as GeoJSON.Feature<GeoJSON.Polygon>).geometry.coordinates);
  if (rings.length === 1) {
    return { type: "Polygon", coordinates: rings[0] } as GeoJsonObject;
  }
  return { type: "MultiPolygon", coordinates: rings } as GeoJsonObject;
}

function featureGroupToLineGeometry(featureGroup: L.FeatureGroup): GeoJsonObject | null {
  const layers = featureGroup.getLayers() as L.Polyline[];
  if (layers.length === 0) {
    return null;
  }
  return (layers[0].toGeoJSON() as GeoJSON.Feature<GeoJSON.LineString>).geometry as GeoJsonObject;
}

function drawShapeOptionsForMode(mode: MonitoringGeometryEditorMode) {
  const disabled = false as const;
  return {
    polygon: mode === "area_boundary" || mode === "zone_polygon" ? { allowIntersection: false } : disabled,
    circle: mode === "zone_circle" ? {} : disabled,
    polyline: mode === "zone_line" ? {} : disabled,
    rectangle: disabled,
    marker: disabled,
    circlemarker: disabled,
  };
}

function DrawLayer({
  mode,
  value,
  onChange,
  onInteractionChange,
}: {
  mode: MonitoringGeometryEditorMode;
  value: GeometryEditorValue;
  onChange: (next: GeometryEditorValue) => void;
  onInteractionChange: (state: GeometryEditorInteractionState) => void;
}) {
  const map = useMap();
  const featureGroupRef = useRef<L.FeatureGroup | null>(null);
  const lastEmittedRef = useRef<GeometryEditorValue>(EMPTY_GEOMETRY_EDITOR_VALUE);
  const onChangeRef = useRef(onChange);
  onChangeRef.current = onChange;
  const onInteractionChangeRef = useRef(onInteractionChange);
  onInteractionChangeRef.current = onInteractionChange;

  // Mount once: creates the one FeatureGroup this editor ever manages,
  // and the one Leaflet.draw toolbar scoped to exactly the shape this
  // mode allows (see drawShapeOptionsForMode). Cleaned up on unmount.
  //
  // lastEmittedRef is reset here, not just declared once via useRef's
  // initializer -- it records what has been synced into *this specific*
  // FeatureGroup instance, so it must not outlive that instance. Without
  // this reset, React StrictMode's development-only double-invoke of
  // effects (mount -> cleanup -> remount) leaves a stale "already
  // synced" value behind: the first (discarded) mount hydrates its
  // FeatureGroup and records the value in lastEmittedRef, that
  // FeatureGroup is then torn down by cleanup, and the second (surviving)
  // mount's controlled-sync effect sees the value already marked as
  // synced and skips hydrating the *new* FeatureGroup -- leaving a
  // persisted boundary/zone invisible on reload even though the data
  // loaded correctly (Phase 6.1E-R3F).
  useEffect(() => {
    const featureGroup = new L.FeatureGroup();
    featureGroup.addTo(map);
    featureGroupRef.current = featureGroup;
    lastEmittedRef.current = EMPTY_GEOMETRY_EDITOR_VALUE;

    const drawControl = new L.Control.Draw({
      draw: drawShapeOptionsForMode(mode),
      edit: { featureGroup, remove: false },
    });
    map.addControl(drawControl);

    function emit(next: GeometryEditorValue) {
      lastEmittedRef.current = next;
      onChangeRef.current(next);
    }

    function currentDraftValue(): GeometryEditorValue {
      if (mode === "zone_circle") {
        const [layer] = featureGroup.getLayers() as L.Circle[];
        if (!layer) {
          return EMPTY_GEOMETRY_EDITOR_VALUE;
        }
        const center = layer.getLatLng();
        return {
          geojson: null,
          centerLatitude: center.lat,
          centerLongitude: center.lng,
          radiusMeter: layer.getRadius(),
        };
      }
      const geojson = mode === "zone_line" ? featureGroupToLineGeometry(featureGroup) : featureGroupToPolygonGeometry(featureGroup);
      return { geojson, centerLatitude: null, centerLongitude: null, radiusMeter: null };
    }

    function handleCreated(event: L.LeafletEvent) {
      const drawEvent = event as unknown as { layer: L.Layer };
      const hasExistingDraft = featureGroup.getLayers().length > 0;
      if (hasExistingDraft) {
        const confirmed = window.confirm(
          "การวาดรูปทรงใหม่จะแทนที่ร่างปัจจุบันที่ยังไม่ได้บันทึก ต้องการดำเนินการต่อหรือไม่?",
        );
        if (!confirmed) {
          return;
        }
      }
      featureGroup.clearLayers();
      featureGroup.addLayer(drawEvent.layer);
      emit(currentDraftValue());
    }

    function handleEditedOrDeleted() {
      emit(currentDraftValue());
    }

    // Interaction-state reporting is deliberately separate from the
    // geometry events above: drawstart/drawstop/editstart/editstop never
    // read or touch featureGroup/draft geometry, and never call
    // onChangeRef -- they only tell the caller whether the shape
    // currently on screen is confirmed (idle) or an unconfirmed,
    // in-progress Leaflet gesture (drawing/editing) that onChange has
    // not (yet) been told about (Phase 6.1E-R3F2).
    function handleDrawStart() {
      onInteractionChangeRef.current("drawing");
    }
    function handleDrawStop() {
      onInteractionChangeRef.current("idle");
    }
    function handleEditStart() {
      onInteractionChangeRef.current("editing");
    }
    function handleEditStop() {
      onInteractionChangeRef.current("idle");
    }

    map.on(L.Draw.Event.CREATED, handleCreated);
    map.on(L.Draw.Event.EDITED, handleEditedOrDeleted);
    map.on(L.Draw.Event.DELETED, handleEditedOrDeleted);
    map.on(L.Draw.Event.DRAWSTART, handleDrawStart);
    map.on(L.Draw.Event.DRAWSTOP, handleDrawStop);
    map.on(L.Draw.Event.EDITSTART, handleEditStart);
    map.on(L.Draw.Event.EDITSTOP, handleEditStop);

    return () => {
      map.off(L.Draw.Event.CREATED, handleCreated);
      map.off(L.Draw.Event.EDITED, handleEditedOrDeleted);
      map.off(L.Draw.Event.DELETED, handleEditedOrDeleted);
      map.off(L.Draw.Event.DRAWSTART, handleDrawStart);
      map.off(L.Draw.Event.DRAWSTOP, handleDrawStop);
      map.off(L.Draw.Event.EDITSTART, handleEditStart);
      map.off(L.Draw.Event.EDITSTOP, handleEditStop);
      map.removeControl(drawControl);
      map.removeLayer(featureGroup);
      featureGroupRef.current = null;
      // A torn-down FeatureGroup can no longer be mid-draw/mid-edit --
      // explicitly reporting idle here means a caller's tracked
      // interaction state can never be left stuck on "drawing"/"editing"
      // across a remount (StrictMode) or an unmount that outlives this
      // effect instance for any reason.
      onInteractionChangeRef.current("idle");
    };
  }, [map, mode]);

  // Controlled sync: whenever `value` changes from *outside* this
  // editor's own last emit (a fresh load, a Reset-to-last-saved, or a
  // raw-GeoJSON-fallback edit -- see MonitoringZoneFormPage), rebuild
  // the feature group's layer(s) to match. Skipped when `value` is
  // exactly what this editor itself just emitted, so a user's own draw/
  // edit gesture is never redrawn out from under them.
  useEffect(() => {
    const featureGroup = featureGroupRef.current;
    if (!featureGroup) {
      return;
    }
    if (isEqualValue(value, lastEmittedRef.current)) {
      return;
    }
    featureGroup.clearLayers();
    lastEmittedRef.current = value;

    if (mode === "zone_circle") {
      if (value.centerLatitude !== null && value.centerLongitude !== null && value.radiusMeter !== null) {
        const circle = L.circle([value.centerLatitude, value.centerLongitude], { radius: value.radiusMeter });
        featureGroup.addLayer(circle);
        map.fitBounds(circle.getBounds(), { maxZoom: 14 });
      }
      return;
    }

    if (value.geojson !== null) {
      const loaded = L.geoJSON(value.geojson);
      loaded.eachLayer((layer) => featureGroup.addLayer(layer));
      const bounds = featureGroup.getBounds();
      if (bounds.isValid()) {
        map.fitBounds(bounds, { maxZoom: 14 });
      }
    }
  }, [map, mode, value]);

  return null;
}

export interface MonitoringGeometryEditorProps {
  mode: MonitoringGeometryEditorMode;
  value: GeometryEditorValue;
  onChange: (next: GeometryEditorValue) => void;
  /** Reports whether an unconfirmed Leaflet Draw gesture is currently in
   * progress (Phase 6.1E-R3F2). Optional and defaults to a no-op so
   * this remains backward compatible with any caller that only cares
   * about committed geometry via onChange. */
  onInteractionChange?: (state: GeometryEditorInteractionState) => void;
  heightPx?: number;
}

const NOOP_INTERACTION_CHANGE = () => undefined;

/** Shared interactive Leaflet.draw-based geometry editor for the
 * Monitoring Area boundary editor and MonitoringZoneFormPage (Phase
 * 6.1E-R3). A controlled component: `value` is the single source of
 * truth (owned by the caller), `onChange` is the only way the editor
 * ever reports a new draft -- it never holds geometry state the
 * caller cannot see or reproduce. The Operations Map never uses this
 * component; it stays read-only (see OperationsMapView). */
export function MonitoringGeometryEditor({
  mode,
  value,
  onChange,
  onInteractionChange = NOOP_INTERACTION_CHANGE,
  heightPx = 360,
}: MonitoringGeometryEditorProps) {
  return (
    <div className={styles.mapWrap} style={{ height: heightPx }} data-testid="geometry-editor-map">
      <MapContainer center={DEFAULT_CENTER} zoom={DEFAULT_ZOOM} className={styles.map}>
        <TileLayer url={TILE_URL} attribution={TILE_ATTRIBUTION} />
        <DrawLayer mode={mode} value={value} onChange={onChange} onInteractionChange={onInteractionChange} />
      </MapContainer>
    </div>
  );
}
