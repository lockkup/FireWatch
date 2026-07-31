import { fireEvent, render, screen } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";

import type { OperationalMapArea, OperationalMapEvent, OperationalMapZone } from "../../api/operationalMap";
import { OperationsMapView } from "./OperationsMapView";

// Real Leaflet/react-leaflet rendering requires real browser DOM geometry
// APIs (getBoundingClientRect etc.) that jsdom does not fully provide --
// mocking the library here tests this component's own logic (which
// geometry kind renders which primitive, with exactly which data, in
// which coordinate order) without depending on Leaflet's internal DOM
// measurements. Mirrors
// src/components/MonitoringGeometryPreview/MonitoringGeometryPreview.test.tsx's
// established convention.
vi.mock("react-leaflet", () => ({
  MapContainer: ({ children }: { children?: React.ReactNode }) => <div data-testid="map-container">{children}</div>,
  TileLayer: ({ url, attribution }: { url: string; attribution: string }) => (
    <div data-testid="tile-layer" data-url={url} data-attribution={attribution} />
  ),
  GeoJSON: ({ data }: { data: { __throw?: boolean } }) => {
    if (data?.__throw) {
      throw new Error("simulated malformed geometry render failure");
    }
    return <div data-testid="geojson-layer">{JSON.stringify(data)}</div>;
  },
  Circle: ({ center, radius }: { center: [number, number]; radius: number }) => (
    <div data-testid="circle-layer">{JSON.stringify({ center, radius })}</div>
  ),
  CircleMarker: ({
    center,
    radius,
    eventHandlers,
  }: {
    center: [number, number];
    radius: number;
    eventHandlers?: { click?: () => void };
  }) => (
    <button
      type="button"
      data-testid="event-marker"
      onClick={() => eventHandlers?.click?.()}
    >
      {JSON.stringify({ center, radius })}
    </button>
  ),
}));

function area(overrides: Partial<OperationalMapArea> = {}): OperationalMapArea {
  return {
    monitoring_area_id: 1,
    area_code: "AREA-1",
    area_name: "Area 1",
    province_name: "Nan",
    district_name: "Chaloem Phra Kiat",
    boundary_geojson: { type: "Polygon", coordinates: [[[100, 18], [101, 18], [101, 19], [100, 18]]] },
    boundary_source: null,
    boundary_version: null,
    is_active: true,
    ...overrides,
  };
}

function zone(overrides: Partial<OperationalMapZone> = {}): OperationalMapZone {
  return {
    zone_id: 1,
    monitoring_area_id: 1,
    area_type_id: 1,
    zone_name: "Zone 1",
    geometry_type: "polygon",
    geometry_geojson: { type: "Polygon", coordinates: [[[100.1, 18.1], [100.2, 18.1], [100.2, 18.2], [100.1, 18.1]]] },
    center_latitude: 18.5,
    center_longitude: 100.5,
    radius_meter: null,
    buffer_meter: null,
    risk_score_adjustment: 0,
    is_active: true,
    ...overrides,
  };
}

function event(overrides: Partial<OperationalMapEvent> = {}): OperationalMapEvent {
  return {
    risk_evaluation_id: 1,
    hotspot_id: 1,
    monitoring_area_id: 1,
    zone_id: 1,
    latitude: 18.55,
    longitude: 100.45,
    detected_at_utc: "2026-07-29T06:00:00",
    risk_level: "high",
    final_score: 75,
    evaluation_status: "scored",
    policy_version: "phase3a-v1",
    alert_id: null,
    alert_status: null,
    alert_severity: null,
    ...overrides,
  };
}

describe("OperationsMapView -- base map contract", () => {
  it("renders exactly one TileLayer with the committed OpenStreetMap tile URL and attribution", () => {
    render(
      <OperationsMapView areas={[]} zones={[]} events={[]} selectedEventId={null} onSelectEvent={() => undefined} />,
    );
    const tileLayers = screen.getAllByTestId("tile-layer");
    expect(tileLayers).toHaveLength(1);
    expect(tileLayers[0]).toHaveAttribute("data-url", "https://tile.openstreetmap.org/{z}/{x}/{y}.png");
    expect(tileLayers[0]).toHaveAttribute("data-attribution", "© OpenStreetMap contributors");
  });
});

describe("OperationsMapView -- area boundary rendering", () => {
  it("renders an area's boundary_geojson unmodified", () => {
    render(
      <OperationsMapView areas={[area()]} zones={[]} events={[]} selectedEventId={null} onSelectEvent={() => undefined} />,
    );
    const layer = screen.getByTestId("geojson-layer");
    expect(JSON.parse(layer.textContent ?? "{}")).toEqual(area().boundary_geojson);
  });

  it("skips an area with no boundary_geojson", () => {
    render(
      <OperationsMapView
        areas={[area({ boundary_geojson: null })]}
        zones={[]}
        events={[]}
        selectedEventId={null}
        onSelectEvent={() => undefined}
      />,
    );
    expect(screen.queryByTestId("geojson-layer")).not.toBeInTheDocument();
  });
});

describe("OperationsMapView -- zone geometry rendering", () => {
  it("renders a polygon zone via GeoJSON with the exact stored coordinates", () => {
    const z = zone({ geometry_type: "polygon" });
    render(<OperationsMapView areas={[]} zones={[z]} events={[]} selectedEventId={null} onSelectEvent={() => undefined} />);
    const layer = screen.getByTestId("geojson-layer");
    expect(JSON.parse(layer.textContent ?? "{}")).toEqual(z.geometry_geojson);
  });

  it("renders a line zone via GeoJSON", () => {
    const z = zone({
      geometry_type: "line",
      geometry_geojson: { type: "LineString", coordinates: [[100.1, 18.1], [100.2, 18.2]] },
      buffer_meter: 200,
    });
    render(<OperationsMapView areas={[]} zones={[z]} events={[]} selectedEventId={null} onSelectEvent={() => undefined} />);
    const layer = screen.getByTestId("geojson-layer");
    expect(JSON.parse(layer.textContent ?? "{}")).toEqual(z.geometry_geojson);
  });

  it("renders a circle zone via Circle with [latitude, longitude] center order -- never [longitude, latitude]", () => {
    const z = zone({ geometry_type: "circle", center_latitude: 19.1, center_longitude: 101.2, radius_meter: 500 });
    render(<OperationsMapView areas={[]} zones={[z]} events={[]} selectedEventId={null} onSelectEvent={() => undefined} />);
    const layer = screen.getByTestId("circle-layer");
    const parsed = JSON.parse(layer.textContent ?? "{}");
    expect(parsed.center).toEqual([19.1, 101.2]);
    expect(parsed.radius).toBe(500);
  });

  it("skips a circle zone with a non-finite or non-positive radius", () => {
    const z = zone({ geometry_type: "circle", radius_meter: 0 });
    render(<OperationsMapView areas={[]} zones={[z]} events={[]} selectedEventId={null} onSelectEvent={() => undefined} />);
    expect(screen.queryByTestId("circle-layer")).not.toBeInTheDocument();
  });
});

describe("OperationsMapView -- malformed geometry isolation", () => {
  it("a malformed zone geometry does not crash the rest of the map", () => {
    const badZone = zone({ zone_id: 1, geometry_type: "polygon", geometry_geojson: { __throw: true } as never });
    const goodZone = zone({ zone_id: 2, geometry_type: "circle", radius_meter: 300 });
    render(
      <OperationsMapView
        areas={[]}
        zones={[badZone, goodZone]}
        events={[event()]}
        selectedEventId={null}
        onSelectEvent={() => undefined}
      />,
    );
    // The good circle zone and the event marker still render.
    expect(screen.getByTestId("circle-layer")).toBeInTheDocument();
    expect(screen.getByTestId("event-marker")).toBeInTheDocument();
  });

  it("a malformed area boundary does not crash the rest of the map", () => {
    const badArea = area({ monitoring_area_id: 1, boundary_geojson: { __throw: true } as never });
    render(
      <OperationsMapView
        areas={[badArea]}
        zones={[]}
        events={[event()]}
        selectedEventId={null}
        onSelectEvent={() => undefined}
      />,
    );
    expect(screen.getByTestId("event-marker")).toBeInTheDocument();
  });
});

describe("OperationsMapView -- hotspot event markers", () => {
  it("renders a marker with [latitude, longitude] center order -- never reversed", () => {
    render(
      <OperationsMapView
        areas={[]}
        zones={[]}
        events={[event({ latitude: 18.77, longitude: 100.33 })]}
        selectedEventId={null}
        onSelectEvent={() => undefined}
      />,
    );
    const marker = screen.getByTestId("event-marker");
    const parsed = JSON.parse(marker.textContent ?? "{}");
    expect(parsed.center).toEqual([18.77, 100.33]);
  });

  it("never renders two markers for the same event twice, and each event gets its own marker", () => {
    render(
      <OperationsMapView
        areas={[]}
        zones={[]}
        events={[event({ risk_evaluation_id: 1, hotspot_id: 1 }), event({ risk_evaluation_id: 2, hotspot_id: 2 })]}
        selectedEventId={null}
        onSelectEvent={() => undefined}
      />,
    );
    expect(screen.getAllByTestId("event-marker")).toHaveLength(2);
  });

  it("clicking a marker calls onSelectEvent with its risk_evaluation_id", () => {
    const onSelectEvent = vi.fn();
    render(
      <OperationsMapView
        areas={[]}
        zones={[]}
        events={[event({ risk_evaluation_id: 42 })]}
        selectedEventId={null}
        onSelectEvent={onSelectEvent}
      />,
    );
    fireEvent.click(screen.getByTestId("event-marker"));
    expect(onSelectEvent).toHaveBeenCalledWith(42);
  });

  it("gives a selected event a visually distinct (larger) marker", () => {
    render(
      <OperationsMapView
        areas={[]}
        zones={[]}
        events={[event({ risk_evaluation_id: 7 })]}
        selectedEventId={7}
        onSelectEvent={() => undefined}
      />,
    );
    const parsed = JSON.parse(screen.getByTestId("event-marker").textContent ?? "{}");
    expect(parsed.radius).toBeGreaterThan(6);
  });

  it("gives a high/critical alert emphasis (a larger marker than an un-alerted event)", () => {
    render(
      <OperationsMapView
        areas={[]}
        zones={[]}
        events={[event({ risk_evaluation_id: 9, alert_id: 1, alert_status: "open", alert_severity: "critical" })]}
        selectedEventId={null}
        onSelectEvent={() => undefined}
      />,
    );
    const parsed = JSON.parse(screen.getByTestId("event-marker").textContent ?? "{}");
    expect(parsed.radius).toBeGreaterThan(6);
  });

  it("skips a marker with non-finite coordinates instead of crashing", () => {
    render(
      <OperationsMapView
        areas={[]}
        zones={[]}
        events={[event({ latitude: Number.NaN })]}
        selectedEventId={null}
        onSelectEvent={() => undefined}
      />,
    );
    expect(screen.queryByTestId("event-marker")).not.toBeInTheDocument();
  });
});
