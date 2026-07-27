import type { GeoJsonObject } from "geojson";
import { Component, type ReactNode } from "react";
import { Circle, GeoJSON, MapContainer, TileLayer } from "react-leaflet";

import styles from "./MonitoringGeometryPreview.module.css";

/** Same OpenStreetMap tile source already used by Phase 1's (now
 * removed) MonitoringMapCard -- reused here, not a new external
 * provider. */
const TILE_URL = "https://tile.openstreetmap.org/{z}/{x}/{y}.png";
const TILE_ATTRIBUTION = "© OpenStreetMap contributors";
const DEFAULT_CENTER: [number, number] = [19.56, 101.07];
const DEFAULT_ZOOM = 11;
const GEOMETRY_ZOOM = 13;

export type PreviewGeometry =
  | { kind: "polygon" | "line"; geojson: unknown }
  | { kind: "circle"; centerLatitude: number; centerLongitude: number; radiusMeter: number };

/** Reads (never mutates) a parsed GeoJSON value to find a representative
 * center for the preview map only -- coordinates are never reordered or
 * altered; <GeoJSON> below is always given the caller's original,
 * untouched object. */
function collectLngLatPairs(node: unknown, out: Array<[number, number]>): void {
  if (Array.isArray(node)) {
    if (node.length >= 2 && typeof node[0] === "number" && typeof node[1] === "number") {
      out.push([node[0], node[1]]);
      return;
    }
    for (const child of node) {
      collectLngLatPairs(child, out);
    }
    return;
  }
  if (node && typeof node === "object") {
    for (const value of Object.values(node as Record<string, unknown>)) {
      collectLngLatPairs(value, out);
    }
  }
}

function centerOfGeojson(geojson: unknown): [number, number] | null {
  const pairs: Array<[number, number]> = [];
  collectLngLatPairs(geojson, pairs);
  if (pairs.length === 0) {
    return null;
  }
  const sum = pairs.reduce(
    (acc, [lng, lat]) => [acc[0] + lng, acc[1] + lat] as [number, number],
    [0, 0] as [number, number],
  );
  return [sum[1] / pairs.length, sum[0] / pairs.length];
}

interface PreviewErrorBoundaryState {
  hasError: boolean;
}

/** Map rendering (Leaflet, GeoJSON parsing) can throw for a shape this
 * component's own light preflight didn't anticipate -- an error boundary
 * is the only way to keep the surrounding form usable per Phase 4D
 * section I ("the form must remain usable if the preview cannot
 * render"); the preview is informative only, never authoritative. */
class PreviewErrorBoundary extends Component<{ children: ReactNode }, PreviewErrorBoundaryState> {
  state: PreviewErrorBoundaryState = { hasError: false };

  static getDerivedStateFromError(): PreviewErrorBoundaryState {
    return { hasError: true };
  }

  componentDidUpdate(prevProps: { children: ReactNode }): void {
    if (prevProps.children !== this.props.children && this.state.hasError) {
      this.setState({ hasError: false });
    }
  }

  render(): ReactNode {
    if (this.state.hasError) {
      return <PreviewUnavailable />;
    }
    return this.props.children;
  }
}

function PreviewUnavailable() {
  return (
    <div className={styles.unavailable} role="status">
      ไม่สามารถแสดงตัวอย่างแผนที่ได้ในขณะนี้ กรุณาตรวจสอบข้อมูลรูปทรงและกรอกฟอร์มต่อได้ตามปกติ
    </div>
  );
}

/** Read-only, informative-only geometry preview shared by the zone
 * create/edit form and the zone detail page. Never repairs, normalizes,
 * or reorders the geometry it is given -- backend validation remains
 * the sole authority on whether the geometry is actually valid. */
export function MonitoringGeometryPreview({ geometry }: { geometry: PreviewGeometry | null }) {
  if (geometry === null) {
    return <PreviewUnavailable />;
  }

  if (geometry.kind === "circle") {
    if (
      !Number.isFinite(geometry.centerLatitude) ||
      !Number.isFinite(geometry.centerLongitude) ||
      !Number.isFinite(geometry.radiusMeter) ||
      geometry.radiusMeter <= 0
    ) {
      return <PreviewUnavailable />;
    }
    const center: [number, number] = [geometry.centerLatitude, geometry.centerLongitude];
    return (
      <PreviewErrorBoundary>
        <div className={styles.mapWrap}>
          <MapContainer center={center} zoom={GEOMETRY_ZOOM} className={styles.map} scrollWheelZoom={false}>
            <TileLayer url={TILE_URL} attribution={TILE_ATTRIBUTION} />
            <Circle center={center} radius={geometry.radiusMeter} />
          </MapContainer>
        </div>
      </PreviewErrorBoundary>
    );
  }

  const center = centerOfGeojson(geometry.geojson) ?? DEFAULT_CENTER;
  const zoom = centerOfGeojson(geometry.geojson) ? GEOMETRY_ZOOM : DEFAULT_ZOOM;

  return (
    <PreviewErrorBoundary>
      <div className={styles.mapWrap}>
        <MapContainer center={center} zoom={zoom} className={styles.map} scrollWheelZoom={false}>
          <TileLayer url={TILE_URL} attribution={TILE_ATTRIBUTION} />
          <GeoJSON key={JSON.stringify(geometry.geojson)} data={geometry.geojson as unknown as GeoJsonObject} />
        </MapContainer>
      </div>
    </PreviewErrorBoundary>
  );
}
