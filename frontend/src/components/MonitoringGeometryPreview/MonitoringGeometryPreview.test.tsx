import { render, screen } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";

import { MonitoringGeometryPreview, type PreviewGeometry } from "./MonitoringGeometryPreview";

// Real Leaflet/react-leaflet rendering requires real browser DOM geometry
// APIs (getBoundingClientRect etc.) that jsdom does not fully provide --
// mocking the library here tests this component's own logic (which
// geometry kind renders which primitive, with exactly which data) without
// depending on Leaflet's internal DOM measurements.
vi.mock("react-leaflet", () => ({
  MapContainer: ({ children }: { children?: React.ReactNode }) => <div data-testid="map-container">{children}</div>,
  TileLayer: () => <div data-testid="tile-layer" />,
  GeoJSON: ({ data }: { data: { __throw?: boolean } }) => {
    if (data.__throw) {
      throw new Error("simulated Leaflet GeoJSON render failure");
    }
    return <div data-testid="geojson-layer">{JSON.stringify(data)}</div>;
  },
  Circle: ({ center, radius }: { center: [number, number]; radius: number }) => (
    <div data-testid="circle-layer">{JSON.stringify({ center, radius })}</div>
  ),
}));

describe("MonitoringGeometryPreview -- fallback states", () => {
  it("shows the unavailable message for a null geometry", () => {
    render(<MonitoringGeometryPreview geometry={null} />);
    expect(screen.getByText(/ไม่สามารถแสดงตัวอย่างแผนที่ได้/)).toBeInTheDocument();
  });

  it("shows the unavailable message for a circle with a non-finite radius", () => {
    const geometry: PreviewGeometry = { kind: "circle", centerLatitude: 19, centerLongitude: 101, radiusMeter: NaN };
    render(<MonitoringGeometryPreview geometry={geometry} />);
    expect(screen.getByText(/ไม่สามารถแสดงตัวอย่างแผนที่ได้/)).toBeInTheDocument();
  });

  it("shows the unavailable message for a circle with a zero/negative radius", () => {
    const geometry: PreviewGeometry = { kind: "circle", centerLatitude: 19, centerLongitude: 101, radiusMeter: 0 };
    render(<MonitoringGeometryPreview geometry={geometry} />);
    expect(screen.getByText(/ไม่สามารถแสดงตัวอย่างแผนที่ได้/)).toBeInTheDocument();
  });
});

describe("MonitoringGeometryPreview -- renders exact, unmodified geometry", () => {
  it("renders a Circle with the exact center/radius given -- no unit conversion or recalculation", () => {
    const geometry: PreviewGeometry = { kind: "circle", centerLatitude: 19.5, centerLongitude: 101.2, radiusMeter: 300 };
    render(<MonitoringGeometryPreview geometry={geometry} />);
    const layer = screen.getByTestId("circle-layer");
    expect(JSON.parse(layer.textContent ?? "{}")).toEqual({ center: [19.5, 101.2], radius: 300 });
  });

  it("renders a GeoJSON layer with the exact, unreordered coordinates given for a polygon", () => {
    const rawGeojson = { type: "Polygon", coordinates: [[[101.05, 19.61], [101.1, 19.6], [101.05, 19.61]]] };
    const geometry: PreviewGeometry = { kind: "polygon", geojson: rawGeojson };
    render(<MonitoringGeometryPreview geometry={geometry} />);
    const layer = screen.getByTestId("geojson-layer");
    expect(JSON.parse(layer.textContent ?? "{}")).toEqual(rawGeojson);
  });

  it("renders a GeoJSON layer for a line geometry the same way as polygon", () => {
    const rawGeojson = { type: "LineString", coordinates: [[101.0, 19.5], [101.2, 19.6]] };
    const geometry: PreviewGeometry = { kind: "line", geojson: rawGeojson };
    render(<MonitoringGeometryPreview geometry={geometry} />);
    const layer = screen.getByTestId("geojson-layer");
    expect(JSON.parse(layer.textContent ?? "{}")).toEqual(rawGeojson);
  });
});

describe("MonitoringGeometryPreview -- render failure never blocks the surrounding form", () => {
  it("falls back to the unavailable message when the map layer throws during render", () => {
    const originalConsoleError = console.error;
    console.error = vi.fn();
    try {
      const geometry: PreviewGeometry = { kind: "polygon", geojson: { __throw: true } };
      render(<MonitoringGeometryPreview geometry={geometry} />);
      expect(screen.getByText(/ไม่สามารถแสดงตัวอย่างแผนที่ได้/)).toBeInTheDocument();
    } finally {
      console.error = originalConsoleError;
    }
  });
});
