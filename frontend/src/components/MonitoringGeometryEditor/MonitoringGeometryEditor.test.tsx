import type { GeoJsonObject } from "geojson";
import { render, screen } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { EMPTY_GEOMETRY_EDITOR_VALUE, type GeometryEditorValue, type MonitoringGeometryEditorMode } from "./geometryEditorValue";
import { MonitoringGeometryEditor } from "./MonitoringGeometryEditor";

// Real Leaflet/Leaflet.draw need real browser pixel geometry (a sized
// map container, mouse->latlng projection) that jsdom does not
// provide -- these fakes exercise this component's own logic (replace-
// on-create with confirmation, Polygon/MultiPolygon combination,
// circle center/radius extraction, controlled value sync) without
// depending on any of that, mirroring the project's existing
// convention of mocking react-leaflet at the module boundary
// (OperationsMapView.test.tsx, MonitoringGeometryPreview.test.tsx) --
// extended here to also cover the raw Leaflet/Leaflet.draw APIs this
// editor calls directly (map.on/addControl/FeatureGroup/geoJSON),
// since no third-party React binding for Leaflet.draw is used.

type Handler = (event: unknown) => void;

let mapEventHandlers: Record<string, Handler[]>;
let fakeMap: {
  on: (event: string, handler: Handler) => void;
  off: (event: string, handler: Handler) => void;
  addControl: () => void;
  removeControl: () => void;
  removeLayer: () => void;
  fitBounds: () => void;
};
let lastFeatureGroup: { layers: unknown[]; getLayers: () => unknown[]; clearLayers: () => void } | null;

function makeFeatureGroup() {
  const fg = {
    layers: [] as unknown[],
    addTo: () => fg,
    addLayer: (layer: unknown) => {
      fg.layers.push(layer);
    },
    clearLayers: () => {
      fg.layers = [];
    },
    getLayers: () => fg.layers,
    getBounds: () => ({ isValid: () => fg.layers.length > 0 }),
  };
  lastFeatureGroup = fg;
  return fg;
}

vi.mock("leaflet-draw", () => ({}));

vi.mock("leaflet", () => {
  const Draw = { Event: { CREATED: "draw:created", EDITED: "draw:edited", DELETED: "draw:deleted" } };

  class FeatureGroup {
    constructor() {
      return makeFeatureGroup() as unknown as FeatureGroup;
    }
  }

  class ControlDraw {
    constructor(public options: unknown) {}
  }

  function circle(latlng: [number, number], options: { radius: number }) {
    return {
      getLatLng: () => ({ lat: latlng[0], lng: latlng[1] }),
      getRadius: () => options.radius,
      getBounds: () => ({}),
    };
  }

  function geoJSON(geojson: GeoJsonObject & { type: string; coordinates?: unknown }) {
    const layers: Array<{ toGeoJSON: () => { type: string; geometry: unknown } }> = [];
    if (geojson.type === "Polygon") {
      layers.push({ toGeoJSON: () => ({ type: "Feature", geometry: geojson }) });
    } else if (geojson.type === "MultiPolygon") {
      const coordinates = geojson.coordinates as unknown[];
      for (const ring of coordinates) {
        layers.push({
          toGeoJSON: () => ({ type: "Feature", geometry: { type: "Polygon", coordinates: ring } }),
        });
      }
    } else if (geojson.type === "LineString") {
      layers.push({ toGeoJSON: () => ({ type: "Feature", geometry: geojson }) });
    }
    return { eachLayer: (cb: (layer: unknown) => void) => layers.forEach(cb) };
  }

  const L = { FeatureGroup, Control: { Draw: ControlDraw }, circle, geoJSON, Draw };
  return { default: L };
});

vi.mock("react-leaflet", () => ({
  MapContainer: ({ children }: { children?: React.ReactNode }) => <div data-testid="map-container">{children}</div>,
  TileLayer: () => <div data-testid="tile-layer" />,
  useMap: () => fakeMap,
}));

beforeEach(() => {
  mapEventHandlers = {};
  lastFeatureGroup = null;
  fakeMap = {
    on: (event, handler) => {
      (mapEventHandlers[event] ??= []).push(handler);
    },
    off: (event, handler) => {
      mapEventHandlers[event] = (mapEventHandlers[event] ?? []).filter((h) => h !== handler);
    },
    addControl: () => undefined,
    removeControl: () => undefined,
    removeLayer: () => undefined,
    fitBounds: () => undefined,
  };
});

function fireMapEvent(event: string, payload: unknown) {
  for (const handler of mapEventHandlers[event] ?? []) {
    handler(payload);
  }
}

function renderEditor(mode: MonitoringGeometryEditorMode, value: GeometryEditorValue = EMPTY_GEOMETRY_EDITOR_VALUE) {
  const onChange = vi.fn();
  render(<MonitoringGeometryEditor mode={mode} value={value} onChange={onChange} />);
  return { onChange };
}

const _SQUARE_POLYGON: GeoJsonObject = {
  type: "Polygon",
  coordinates: [[[100.0, 19.0], [100.2, 19.0], [100.2, 19.2], [100.0, 19.2], [100.0, 19.0]]],
} as GeoJsonObject;

const _SECOND_SQUARE_POLYGON: GeoJsonObject = {
  type: "Polygon",
  coordinates: [[[101.0, 19.0], [101.2, 19.0], [101.2, 19.2], [101.0, 19.2], [101.0, 19.0]]],
} as GeoJsonObject;

describe("MonitoringGeometryEditor -- rendering", () => {
  it("renders the map container and tile layer", () => {
    renderEditor("zone_polygon");
    expect(screen.getByTestId("map-container")).toBeInTheDocument();
    expect(screen.getByTestId("tile-layer")).toBeInTheDocument();
  });
});

describe("MonitoringGeometryEditor -- polygon draw/edit", () => {
  it("emits Polygon GeoJSON with longitude/latitude order preserved when a polygon is drawn", () => {
    const { onChange } = renderEditor("zone_polygon");

    fireMapEvent("draw:created", { layer: { toGeoJSON: () => ({ type: "Feature", geometry: _SQUARE_POLYGON }) } });

    expect(onChange).toHaveBeenCalledWith({
      geojson: _SQUARE_POLYGON,
      centerLatitude: null,
      centerLongitude: null,
      radiusMeter: null,
    });
  });

  it("requires confirmation before replacing an existing unsaved draft", () => {
    const confirmSpy = vi.spyOn(window, "confirm").mockReturnValue(true);
    const { onChange } = renderEditor("zone_polygon");

    fireMapEvent("draw:created", { layer: { toGeoJSON: () => ({ type: "Feature", geometry: _SQUARE_POLYGON }) } });
    fireMapEvent("draw:created", {
      layer: { toGeoJSON: () => ({ type: "Feature", geometry: _SECOND_SQUARE_POLYGON }) },
    });

    expect(confirmSpy).toHaveBeenCalledTimes(1);
    expect(onChange).toHaveBeenLastCalledWith(
      expect.objectContaining({ geojson: _SECOND_SQUARE_POLYGON }),
    );
    confirmSpy.mockRestore();
  });

  it("declining the replacement confirmation keeps the existing draft", () => {
    const confirmSpy = vi.spyOn(window, "confirm").mockReturnValue(false);
    const { onChange } = renderEditor("zone_polygon");

    fireMapEvent("draw:created", { layer: { toGeoJSON: () => ({ type: "Feature", geometry: _SQUARE_POLYGON }) } });
    fireMapEvent("draw:created", {
      layer: { toGeoJSON: () => ({ type: "Feature", geometry: _SECOND_SQUARE_POLYGON }) },
    });

    expect(onChange).toHaveBeenCalledTimes(1);
    expect(onChange).toHaveBeenLastCalledWith(expect.objectContaining({ geojson: _SQUARE_POLYGON }));
    confirmSpy.mockRestore();
  });

  it("never requires confirmation for the first draw with no prior draft", () => {
    const confirmSpy = vi.spyOn(window, "confirm");
    renderEditor("zone_polygon");

    fireMapEvent("draw:created", { layer: { toGeoJSON: () => ({ type: "Feature", geometry: _SQUARE_POLYGON }) } });

    expect(confirmSpy).not.toHaveBeenCalled();
    confirmSpy.mockRestore();
  });

  it("re-emits the current geometry on edit", () => {
    const { onChange } = renderEditor("zone_polygon");
    fireMapEvent("draw:created", { layer: { toGeoJSON: () => ({ type: "Feature", geometry: _SQUARE_POLYGON }) } });
    onChange.mockClear();

    fireMapEvent("draw:edited", {});

    expect(onChange).toHaveBeenCalledWith(expect.objectContaining({ geojson: _SQUARE_POLYGON }));
  });
});

describe("MonitoringGeometryEditor -- area_boundary MultiPolygon combination", () => {
  it("combines more than one loaded polygon layer into a single MultiPolygon geometry, never a FeatureCollection", () => {
    // A MultiPolygon whose two rings are exactly the two square
    // polygons above -- loading it must produce two Polygon layers in
    // the feature group (see the geoJSON() fake above), which the
    // editor then recombines into one MultiPolygon on edit.
    const value: GeometryEditorValue = {
      geojson: {
        type: "MultiPolygon",
        coordinates: [
          (_SQUARE_POLYGON as unknown as { coordinates: unknown }).coordinates,
          (_SECOND_SQUARE_POLYGON as unknown as { coordinates: unknown }).coordinates,
        ],
      } as unknown as GeoJsonObject,
      centerLatitude: null,
      centerLongitude: null,
      radiusMeter: null,
    };

    const { onChange } = renderEditor("area_boundary", value);
    fireMapEvent("draw:edited", {});

    expect(onChange).toHaveBeenCalledWith(
      expect.objectContaining({
        geojson: expect.objectContaining({ type: "MultiPolygon" }),
      }),
    );
    const emitted = onChange.mock.calls[0][0] as GeometryEditorValue;
    expect((emitted.geojson as unknown as { coordinates: unknown[] }).coordinates).toHaveLength(2);
  });
});

describe("MonitoringGeometryEditor -- circle draw/edit", () => {
  it("emits center_latitude/center_longitude/radius_meter (never GeoJSON) for a drawn circle", () => {
    const { onChange } = renderEditor("zone_circle");

    fireMapEvent("draw:created", {
      layer: { getLatLng: () => ({ lat: 19.1, lng: 101.2 }), getRadius: () => 500 },
    });

    expect(onChange).toHaveBeenCalledWith({
      geojson: null,
      centerLatitude: 19.1,
      centerLongitude: 101.2,
      radiusMeter: 500,
    });
  });
});

describe("MonitoringGeometryEditor -- controlled value sync", () => {
  it("loads an existing polygon value into the feature group on mount", () => {
    const value: GeometryEditorValue = { ...EMPTY_GEOMETRY_EDITOR_VALUE, geojson: _SQUARE_POLYGON };
    renderEditor("zone_polygon", value);

    expect(lastFeatureGroup?.getLayers()).toHaveLength(1);
  });

  it("loads an existing circle value into the feature group on mount", () => {
    const value: GeometryEditorValue = {
      geojson: null,
      centerLatitude: 19.5,
      centerLongitude: 101.1,
      radiusMeter: 750,
    };
    renderEditor("zone_circle", value);

    expect(lastFeatureGroup?.getLayers()).toHaveLength(1);
  });

  it("renders no layer for an empty value", () => {
    renderEditor("zone_line", EMPTY_GEOMETRY_EDITOR_VALUE);

    expect(lastFeatureGroup?.getLayers()).toHaveLength(0);
  });
});
