import type { GeoJsonObject } from "geojson";
import { Component, type ReactNode } from "react";
import { Circle, CircleMarker, GeoJSON, MapContainer, TileLayer } from "react-leaflet";

import type { OperationalMapArea, OperationalMapEvent, OperationalMapZone } from "../../api/operationalMap";
import { eventKey, hasHighEmphasisAlert, riskLevelColor } from "./operationsMapPresentation";
import styles from "./OperationsMapView.module.css";

// Same OpenStreetMap tile source already used by
// MonitoringGeometryPreview (Phase 4D) -- reused here, not a new
// external provider (Phase 4E section M).
const TILE_URL = "https://tile.openstreetmap.org/{z}/{x}/{y}.png";
const TILE_ATTRIBUTION = "© OpenStreetMap contributors";
const DEFAULT_CENTER: [number, number] = [19.56, 101.07];
const DEFAULT_ZOOM = 11;

interface LayerErrorBoundaryState {
  hasError: boolean;
}

/** Isolates one malformed stored geometry (an area boundary or a zone
 * shape) to just that one layer -- Phase 4E section M requires the
 * whole page to keep working when stored geometry is malformed, not
 * that every shape renders. Silently omits only the failing layer
 * (never a visible per-shape error placeholder, which would clutter a
 * map that may have many areas/zones) and never logs the raw geometry
 * (see src/scopeGuards.test.ts). */
class MapLayerErrorBoundary extends Component<{ children: ReactNode }, LayerErrorBoundaryState> {
  state: LayerErrorBoundaryState = { hasError: false };

  static getDerivedStateFromError(): LayerErrorBoundaryState {
    return { hasError: true };
  }

  componentDidUpdate(prevProps: { children: ReactNode }): void {
    if (prevProps.children !== this.props.children && this.state.hasError) {
      this.setState({ hasError: false });
    }
  }

  render(): ReactNode {
    if (this.state.hasError) {
      return null;
    }
    return this.props.children;
  }
}

function AreaBoundaryLayer({ area }: { area: OperationalMapArea }) {
  if (area.boundary_geojson === null) {
    return null;
  }
  return (
    <MapLayerErrorBoundary key={`area-${area.monitoring_area_id}`}>
      <GeoJSON
        key={area.monitoring_area_id}
        data={area.boundary_geojson as unknown as GeoJsonObject}
        pathOptions={{
          color: "#176b4d",
          weight: area.is_active ? 2 : 1,
          fillOpacity: 0.03,
          dashArray: area.is_active ? undefined : "6 4",
        }}
      />
    </MapLayerErrorBoundary>
  );
}

function ZoneGeometryLayer({ zone }: { zone: OperationalMapZone }) {
  const pathOptions = {
    color: "#2474d8",
    weight: zone.is_active ? 1.5 : 1,
    fillOpacity: 0.08,
    dashArray: zone.is_active ? undefined : "4 3",
  };

  if (zone.geometry_type === "circle") {
    if (
      !Number.isFinite(zone.center_latitude) ||
      !Number.isFinite(zone.center_longitude) ||
      !Number.isFinite(zone.radius_meter) ||
      (zone.radius_meter ?? 0) <= 0
    ) {
      return null;
    }
    return (
      <MapLayerErrorBoundary key={`zone-${zone.zone_id}`}>
        <Circle
          center={[zone.center_latitude, zone.center_longitude]}
          radius={zone.radius_meter as number}
          pathOptions={pathOptions}
        />
      </MapLayerErrorBoundary>
    );
  }

  return (
    <MapLayerErrorBoundary key={`zone-${zone.zone_id}`}>
      <GeoJSON
        key={zone.zone_id}
        data={zone.geometry_geojson as unknown as GeoJsonObject}
        pathOptions={pathOptions}
      />
    </MapLayerErrorBoundary>
  );
}

function EventMarker({
  event,
  isSelected,
  onSelect,
}: {
  event: OperationalMapEvent;
  isSelected: boolean;
  onSelect: (riskEvaluationId: number) => void;
}) {
  if (!Number.isFinite(event.latitude) || !Number.isFinite(event.longitude)) {
    return null;
  }
  const emphasize = hasHighEmphasisAlert(event);
  const color = riskLevelColor(event.risk_level);

  return (
    <MapLayerErrorBoundary key={eventKey(event)}>
      <CircleMarker
        center={[event.latitude, event.longitude]}
        radius={isSelected ? 12 : emphasize ? 9 : 6}
        pathOptions={{
          color: isSelected ? "#173129" : emphasize ? "#000000" : color,
          weight: isSelected ? 3 : emphasize ? 2.5 : 1.5,
          fillColor: color,
          fillOpacity: 0.85,
        }}
        eventHandlers={{ click: () => onSelect(event.risk_evaluation_id) }}
      />
    </MapLayerErrorBoundary>
  );
}

export function OperationsMapView({
  areas,
  zones,
  events,
  selectedEventId,
  onSelectEvent,
}: {
  areas: OperationalMapArea[];
  zones: OperationalMapZone[];
  events: OperationalMapEvent[];
  selectedEventId: number | null;
  onSelectEvent: (riskEvaluationId: number) => void;
}) {
  return (
    <div className={styles.mapWrap}>
      <MapContainer center={DEFAULT_CENTER} zoom={DEFAULT_ZOOM} className={styles.map}>
        <TileLayer url={TILE_URL} attribution={TILE_ATTRIBUTION} />
        {areas.map((area) => (
          <AreaBoundaryLayer key={area.monitoring_area_id} area={area} />
        ))}
        {zones.map((zone) => (
          <ZoneGeometryLayer key={zone.zone_id} zone={zone} />
        ))}
        {events.map((event) => (
          <EventMarker
            key={eventKey(event)}
            event={event}
            isSelected={selectedEventId === event.risk_evaluation_id}
            onSelect={onSelectEvent}
          />
        ))}
      </MapContainer>
    </div>
  );
}
