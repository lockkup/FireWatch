import type { CircleMarker as LeafletCircleMarker } from "leaflet";
import "leaflet/dist/leaflet.css";
import { useEffect, useRef, useState, type MutableRefObject } from "react";
import { Circle, CircleMarker, MapContainer, Polygon, Polyline, Popup, Tooltip, TileLayer, useMap } from "react-leaflet";

import {
  mockDistrictBoundary,
  mockGeoDisclaimer,
  mockMapCenter,
  mockMapTileSource,
  mockMapZoom,
  mockMonitoringZones,
  type FireEventMock,
  type RiskFilterValue,
  type ZoneLayerId,
} from "../../mocks/mockDashboardData";
import { RISK_COLORS, ZONE_LAYER_COLORS } from "../../theme/riskColors";
import { IconLayers } from "../icons/Icons";
import styles from "./MonitoringMapCard.module.css";

interface ZoneLayerToggle {
  id: ZoneLayerId;
  label: string;
  color: string;
  active: boolean;
}

const INITIAL_ZONE_LAYERS: ZoneLayerToggle[] = [
  { id: "forest", label: "เขตป่า", color: ZONE_LAYER_COLORS.forest, active: true },
  { id: "factory", label: "โรงงาน", color: ZONE_LAYER_COLORS.factory, active: true },
  { id: "community", label: "ชุมชน", color: ZONE_LAYER_COLORS.community, active: true },
  { id: "watch", label: "แนวเฝ้าระวัง", color: ZONE_LAYER_COLORS.watch, active: true },
];

const TIME_FILTER_OPTIONS = ["วันนี้", "24 ชั่วโมงล่าสุด", "7 วันล่าสุด"];

const LEGEND_ITEMS = [
  { label: "วิกฤต", color: RISK_COLORS.critical },
  { label: "สูง", color: RISK_COLORS.high },
  { label: "ปานกลาง", color: RISK_COLORS.medium },
  { label: "เขตป่า", color: ZONE_LAYER_COLORS.forest },
  { label: "เขตโรงงาน", color: ZONE_LAYER_COLORS.factory },
  { label: "เขตชุมชน", color: ZONE_LAYER_COLORS.community },
  { label: "แนวเฝ้าระวัง", color: ZONE_LAYER_COLORS.watch },
];

const RISK_MARKER_COLOR = RISK_COLORS;

function MapFocusController({
  selectedEvent,
  markerRefs,
}: {
  selectedEvent: FireEventMock | null;
  markerRefs: MutableRefObject<Record<string, LeafletCircleMarker | null>>;
}) {
  const map = useMap();

  useEffect(() => {
    if (!selectedEvent) {
      return;
    }
    map.flyTo([selectedEvent.lat, selectedEvent.lng], 13, { duration: 0.7 });
    markerRefs.current[selectedEvent.id]?.openPopup();
  }, [selectedEvent, map, markerRefs]);

  return null;
}

function MapResizeHandler() {
  const map = useMap();

  useEffect(() => {
    const container = map.getContainer().parentElement;
    if (!container || typeof ResizeObserver === "undefined") {
      return;
    }

    const observer = new ResizeObserver(() => {
      map.invalidateSize();
    });
    observer.observe(container);

    return () => observer.disconnect();
  }, [map]);

  return null;
}

interface MonitoringMapCardProps {
  riskFilter: RiskFilterValue;
  onRiskFilterChange: (value: RiskFilterValue) => void;
  events: FireEventMock[];
  selectedEventId: string | null;
  onSelectEvent: (event: FireEventMock) => void;
}

export function MonitoringMapCard({
  riskFilter,
  onRiskFilterChange,
  events,
  selectedEventId,
  onSelectEvent,
}: MonitoringMapCardProps) {
  const [timeFilter, setTimeFilter] = useState(TIME_FILTER_OPTIONS[0]);
  const [zoneLayers, setZoneLayers] = useState(INITIAL_ZONE_LAYERS);
  const [selectedZoneId, setSelectedZoneId] = useState<string | null>(null);
  const markerRefs = useRef<Record<string, LeafletCircleMarker | null>>({});

  const selectedEvent = events.find((event) => event.id === selectedEventId) ?? null;
  const activeLayerIds = new Set(zoneLayers.filter((layer) => layer.active).map((layer) => layer.id));
  const visibleZones = mockMonitoringZones.filter((zone) => activeLayerIds.has(zone.zoneLayerId));

  function toggleZoneLayer(id: ZoneLayerId) {
    setZoneLayers((layers) =>
      layers.map((layer) => (layer.id === id ? { ...layer, active: !layer.active } : layer)),
    );
  }

  return (
    <article className={styles.mapCard}>
      <div className={styles.toolbar}>
        <div className={styles.filterGroup}>
          <label htmlFor="riskFilter">ระดับความเสี่ยง</label>
          <select
            id="riskFilter"
            value={riskFilter}
            onChange={(event) => onRiskFilterChange(event.target.value as RiskFilterValue)}
          >
            <option value="all">ทั้งหมด</option>
            <option value="critical">วิกฤต</option>
            <option value="high">สูง</option>
            <option value="medium">ปานกลาง</option>
          </select>
        </div>

        <div className={styles.filterGroup}>
          <label htmlFor="timeFilter">ช่วงเวลา</label>
          <select id="timeFilter" value={timeFilter} onChange={(event) => setTimeFilter(event.target.value)}>
            {TIME_FILTER_OPTIONS.map((option) => (
              <option key={option} value={option}>
                {option}
              </option>
            ))}
          </select>
        </div>

        <div className={styles.spacer} />

        {zoneLayers.map((layer) => (
          <button
            key={layer.id}
            type="button"
            className={`${styles.zoneToggle} ${layer.active ? styles.zoneToggleActive : ""}`}
            onClick={() => toggleZoneLayer(layer.id)}
          >
            <span className={styles.zoneDot} style={{ backgroundColor: layer.color }} />
            {layer.label}
          </button>
        ))}
      </div>

      <div className={styles.mapWrapper}>
        <MapContainer center={mockMapCenter} zoom={mockMapZoom} className={styles.mapContainer}>
          <TileLayer url={mockMapTileSource.url} attribution={mockMapTileSource.attribution} />

          <Polygon
            positions={mockDistrictBoundary}
            pathOptions={{ color: "#176b4d", weight: 2.5, fillColor: "#78b59d", fillOpacity: 0.08, dashArray: "8 6" }}
          >
            <Popup>
              <div className={styles.popupTitle}>ขอบเขตพื้นที่นำร่อง</div>
              <div className={styles.popupLine}>อำเภอเฉลิมพระเกียรติ จังหวัดน่าน</div>
              <div className={styles.popupDisclaimer}>{mockGeoDisclaimer}</div>
            </Popup>
          </Polygon>

          {visibleZones.map((zone) => {
            const isSelected = zone.id === selectedZoneId;
            const pathOptions = {
              color: zone.color,
              fillColor: zone.color,
              fillOpacity: isSelected ? 0.32 : 0.16,
              weight: isSelected ? 3 : 1.8,
            };
            const clickHandlers = { click: () => setSelectedZoneId(zone.id) };
            const popup = (
              <Popup>
                <div className={styles.popupTitle}>{zone.name}</div>
                <div className={styles.popupLine}>ประเภท: {zone.type}</div>
                <div className={styles.popupLine}>ระดับความเสี่ยง: {zone.riskText}</div>
                <div className={styles.popupDisclaimer}>{mockGeoDisclaimer}</div>
              </Popup>
            );

            if (zone.shape === "polygon" && zone.positions) {
              return (
                <Polygon key={zone.id} positions={zone.positions} pathOptions={pathOptions} eventHandlers={clickHandlers}>
                  {popup}
                </Polygon>
              );
            }

            if (zone.shape === "circle" && zone.center && zone.radiusMeters) {
              return (
                <Circle
                  key={zone.id}
                  center={zone.center}
                  radius={zone.radiusMeters}
                  pathOptions={pathOptions}
                  eventHandlers={clickHandlers}
                >
                  {popup}
                </Circle>
              );
            }

            if (zone.shape === "line" && zone.positions) {
              return (
                <Polyline
                  key={zone.id}
                  positions={zone.positions}
                  pathOptions={{ ...pathOptions, weight: isSelected ? 6 : 4 }}
                  eventHandlers={clickHandlers}
                >
                  {popup}
                </Polyline>
              );
            }

            return null;
          })}

          {events.flatMap((event) => {
            const color = RISK_MARKER_COLOR[event.risk];
            const marker = (
              <CircleMarker
                key={event.id}
                ref={(instance) => {
                  markerRefs.current[event.id] = instance;
                }}
                center={[event.lat, event.lng]}
                radius={event.id === selectedEventId ? 11 : 9}
                pathOptions={{
                  color: "#ffffff",
                  weight: 2,
                  fillColor: color,
                  fillOpacity: 1,
                }}
                eventHandlers={{ click: () => onSelectEvent(event) }}
              >
                <Tooltip>{event.title}</Tooltip>
                <Popup>
                  <div className={styles.popupTitle}>{event.title}</div>
                  <div className={styles.popupLine}>คะแนน AI: {event.score}/100</div>
                  <div className={styles.popupLine}>ระดับ: {event.riskText}</div>
                  <div className={styles.popupLine}>คลิกจุดเพื่อดูรายละเอียด</div>
                </Popup>
              </CircleMarker>
            );

            if (event.risk !== "critical") {
              return [marker];
            }

            const halo = (
              <CircleMarker
                key={`${event.id}-halo`}
                center={[event.lat, event.lng]}
                radius={18}
                pathOptions={{ color, fillColor: color, fillOpacity: 0.15, weight: 0, interactive: false }}
              />
            );

            return [halo, marker];
          })}

          <MapFocusController selectedEvent={selectedEvent} markerRefs={markerRefs} />
          <MapResizeHandler />
        </MapContainer>
      </div>

      <p className={styles.geoDisclaimer}>
        <IconLayers className={styles.geoDisclaimerIcon} />
        {mockGeoDisclaimer}
      </p>

      <div className={styles.legend}>
        {LEGEND_ITEMS.map((item) => (
          <div key={item.label} className={styles.legendItem}>
            <span className={styles.legendSwatch} style={{ backgroundColor: item.color }} />
            {item.label}
          </div>
        ))}
      </div>
    </article>
  );
}
