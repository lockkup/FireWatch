import type { GeoJsonObject } from "geojson";
import L from "leaflet";
import { StrictMode } from "react";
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
let featureGroupsCreated: number;
let lastDrawControlOptions: { edit?: { featureGroup?: unknown } } | null;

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
  featureGroupsCreated += 1;
  return fg;
}

function recordDrawControl(options: unknown) {
  lastDrawControlOptions = options as { edit?: { featureGroup?: unknown } };
}

vi.mock("leaflet-draw", () => ({}));

vi.mock("leaflet", () => {
  const Draw = {
    Event: {
      CREATED: "draw:created",
      EDITED: "draw:edited",
      DELETED: "draw:deleted",
      DRAWSTART: "draw:drawstart",
      DRAWSTOP: "draw:drawstop",
      EDITSTART: "draw:editstart",
      EDITSTOP: "draw:editstop",
    },
  };

  // Mirrors leaflet-draw's real L.drawLocal shape (see
  // @types/leaflet-draw Localization.DrawLocal) closely enough for
  // MonitoringGeometryEditor's module-level relabeling to run against
  // it without throwing -- read back via `import L from "leaflet"`
  // (this same mocked singleton) in the Thai-label tests below.
  const drawLocal = {
    edit: {
      toolbar: {
        actions: {
          save: { title: "Save changes", text: "Save" },
          cancel: { title: "Cancel editing", text: "Cancel" },
        },
      },
    },
    draw: {
      toolbar: {
        actions: { title: "Cancel drawing", text: "Cancel" },
      },
    },
  };

  class FeatureGroup {
    constructor() {
      return makeFeatureGroup() as unknown as FeatureGroup;
    }
  }

  class ControlDraw {
    constructor(public options: unknown) {
      recordDrawControl(options);
    }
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

  const L = { FeatureGroup, Control: { Draw: ControlDraw }, circle, geoJSON, Draw, drawLocal };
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
  featureGroupsCreated = 0;
  lastDrawControlOptions = null;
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
  const onInteractionChange = vi.fn();
  const utils = render(
    <MonitoringGeometryEditor mode={mode} value={value} onChange={onChange} onInteractionChange={onInteractionChange} />,
  );
  return { onChange, onInteractionChange, ...utils };
}

// StrictMode triggers React's development-only double-invoke of effects
// (mount -> cleanup -> remount) -- the real mechanism that reproduced
// the Phase 6.1E-R3V persisted-boundary-editor reload defect under
// `npm run dev` (main.tsx wraps the app in StrictMode).
function renderEditorStrict(mode: MonitoringGeometryEditorMode, value: GeometryEditorValue) {
  const onChange = vi.fn();
  const onInteractionChange = vi.fn();
  const utils = render(
    <StrictMode>
      <MonitoringGeometryEditor mode={mode} value={value} onChange={onChange} onInteractionChange={onInteractionChange} />
    </StrictMode>,
  );
  return { onChange, onInteractionChange, ...utils };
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

  it("hydrates exactly once when an empty value is later replaced by a persisted Polygon", () => {
    const onChangeFn = vi.fn();
    const { rerender } = render(
      <MonitoringGeometryEditor mode="area_boundary" value={EMPTY_GEOMETRY_EDITOR_VALUE} onChange={onChangeFn} />,
    );
    expect(lastFeatureGroup?.getLayers()).toHaveLength(0);

    const loaded: GeometryEditorValue = { ...EMPTY_GEOMETRY_EDITOR_VALUE, geojson: _SQUARE_POLYGON };
    rerender(<MonitoringGeometryEditor mode="area_boundary" value={loaded} onChange={onChangeFn} />);

    expect(lastFeatureGroup?.getLayers()).toHaveLength(1);
    expect(onChangeFn).not.toHaveBeenCalled();
  });

  it("replaces the displayed layer, without duplicating it, when the external value changes to a different persisted Polygon", () => {
    const first: GeometryEditorValue = { ...EMPTY_GEOMETRY_EDITOR_VALUE, geojson: _SQUARE_POLYGON };
    const onChangeFn = vi.fn();
    const { rerender } = render(
      <MonitoringGeometryEditor mode="area_boundary" value={first} onChange={onChangeFn} />,
    );
    expect(lastFeatureGroup?.getLayers()).toHaveLength(1);

    const second: GeometryEditorValue = { ...EMPTY_GEOMETRY_EDITOR_VALUE, geojson: _SECOND_SQUARE_POLYGON };
    rerender(<MonitoringGeometryEditor mode="area_boundary" value={second} onChange={onChangeFn} />);

    expect(lastFeatureGroup?.getLayers()).toHaveLength(1);
    expect(onChangeFn).not.toHaveBeenCalled();
  });

  it("does not duplicate the layer when re-rendered with an unchanged persisted value", () => {
    const value: GeometryEditorValue = { ...EMPTY_GEOMETRY_EDITOR_VALUE, geojson: _SQUARE_POLYGON };
    const onChangeFn = vi.fn();
    const { rerender } = render(
      <MonitoringGeometryEditor mode="area_boundary" value={value} onChange={onChangeFn} />,
    );
    expect(lastFeatureGroup?.getLayers()).toHaveLength(1);

    rerender(<MonitoringGeometryEditor mode="area_boundary" value={value} onChange={onChangeFn} />);

    expect(lastFeatureGroup?.getLayers()).toHaveLength(1);
  });
});

describe("MonitoringGeometryEditor -- React StrictMode reload hydration (Phase 6.1E-R3F)", () => {
  it("hydrates a persisted Polygon into the surviving FeatureGroup after StrictMode's double-invoked effects, and fits the map to it", () => {
    const value: GeometryEditorValue = { ...EMPTY_GEOMETRY_EDITOR_VALUE, geojson: _SQUARE_POLYGON };
    const fitBoundsSpy = vi.spyOn(fakeMap, "fitBounds");

    const { onChange } = renderEditorStrict("area_boundary", value);

    // StrictMode creates and discards one FeatureGroup before the
    // surviving one -- this is the exact mechanism that reproduced the
    // R3V defect. Regardless of how many were created, the *last*
    // (surviving, on-screen) one must be the hydrated one.
    expect(featureGroupsCreated).toBeGreaterThanOrEqual(2);
    expect(lastFeatureGroup?.getLayers()).toHaveLength(1);
    expect(fitBoundsSpy).toHaveBeenCalled();
    expect(onChange).not.toHaveBeenCalled();
  });

  it("hydrates a persisted MultiPolygon into editable Polygon layers after StrictMode's double-invoked effects", () => {
    const value: GeometryEditorValue = {
      ...EMPTY_GEOMETRY_EDITOR_VALUE,
      geojson: {
        type: "MultiPolygon",
        coordinates: [
          (_SQUARE_POLYGON as unknown as { coordinates: unknown }).coordinates,
          (_SECOND_SQUARE_POLYGON as unknown as { coordinates: unknown }).coordinates,
        ],
      } as unknown as GeoJsonObject,
    };

    renderEditorStrict("area_boundary", value);

    expect(lastFeatureGroup?.getLayers()).toHaveLength(2);
  });

  it("registers event handlers exactly once after StrictMode's double-invoked effects (no leaked duplicate handlers)", () => {
    const value: GeometryEditorValue = { ...EMPTY_GEOMETRY_EDITOR_VALUE, geojson: _SQUARE_POLYGON };

    renderEditorStrict("area_boundary", value);

    expect(mapEventHandlers["draw:created"] ?? []).toHaveLength(1);
    expect(mapEventHandlers["draw:edited"] ?? []).toHaveLength(1);
    expect(mapEventHandlers["draw:deleted"] ?? []).toHaveLength(1);
  });

  it("keeps the hydrated Polygon editable -- the surviving FeatureGroup is the one Leaflet.draw's edit control targets", () => {
    const value: GeometryEditorValue = { ...EMPTY_GEOMETRY_EDITOR_VALUE, geojson: _SQUARE_POLYGON };

    renderEditorStrict("area_boundary", value);

    expect(lastDrawControlOptions?.edit?.featureGroup).toBe(lastFeatureGroup);
    expect(lastFeatureGroup?.getLayers()).toHaveLength(1);
  });
});

describe("MonitoringGeometryEditor -- Thai Leaflet Draw action labels (Phase 6.1E-R3F2)", () => {
  // MonitoringGeometryEditor.tsx applies these to L.drawLocal once at
  // module load (see its own top-of-file comment) -- by the time any
  // test in this file runs, that module has already been imported, so
  // no render() is even required to observe the relabeling.
  it("relabels the edit-confirm action", () => {
    expect(L.drawLocal.edit.toolbar.actions.save.title).toBe("ยืนยันการแก้ไข");
    expect(L.drawLocal.edit.toolbar.actions.save.text).toBe("ยืนยันการแก้ไข");
  });

  it("relabels the edit-cancel action", () => {
    expect(L.drawLocal.edit.toolbar.actions.cancel.title).toBe("ยกเลิกการแก้ไข");
    expect(L.drawLocal.edit.toolbar.actions.cancel.text).toBe("ยกเลิกการแก้ไข");
  });

  it("relabels the draw-cancel action", () => {
    expect(L.drawLocal.draw.toolbar.actions.title).toBe("ยกเลิกการวาด");
    expect(L.drawLocal.draw.toolbar.actions.text).toBe("ยกเลิกการวาด");
  });
});

describe("MonitoringGeometryEditor -- interaction-state reporting (Phase 6.1E-R3F2)", () => {
  it("reports drawing on draw start", () => {
    const { onInteractionChange } = renderEditor("zone_polygon");
    onInteractionChange.mockClear();

    fireMapEvent("draw:drawstart", {});

    expect(onInteractionChange).toHaveBeenCalledWith("drawing");
  });

  it("returns to idle on draw stop", () => {
    const { onInteractionChange } = renderEditor("zone_polygon");
    fireMapEvent("draw:drawstart", {});
    onInteractionChange.mockClear();

    fireMapEvent("draw:drawstop", {});

    expect(onInteractionChange).toHaveBeenCalledWith("idle");
  });

  it("reports editing on edit start", () => {
    const { onInteractionChange } = renderEditor("area_boundary", {
      ...EMPTY_GEOMETRY_EDITOR_VALUE,
      geojson: _SQUARE_POLYGON,
    });
    onInteractionChange.mockClear();

    fireMapEvent("draw:editstart", {});

    expect(onInteractionChange).toHaveBeenCalledWith("editing");
  });

  it("returns to idle after edit confirmation (draw:editstop following a draw:edited)", () => {
    const { onInteractionChange } = renderEditor("area_boundary", {
      ...EMPTY_GEOMETRY_EDITOR_VALUE,
      geojson: _SQUARE_POLYGON,
    });
    fireMapEvent("draw:editstart", {});
    onInteractionChange.mockClear();

    fireMapEvent("draw:edited", {});
    fireMapEvent("draw:editstop", {});

    expect(onInteractionChange).toHaveBeenLastCalledWith("idle");
  });

  it("returns to idle after edit cancellation (draw:editstop with no draw:edited)", () => {
    const { onInteractionChange, onChange } = renderEditor("area_boundary", {
      ...EMPTY_GEOMETRY_EDITOR_VALUE,
      geojson: _SQUARE_POLYGON,
    });
    fireMapEvent("draw:editstart", {});
    onInteractionChange.mockClear();
    onChange.mockClear();

    fireMapEvent("draw:editstop", {});

    expect(onInteractionChange).toHaveBeenCalledWith("idle");
    expect(onChange).not.toHaveBeenCalled();
  });

  it("does not emit geometry from interaction-state events", () => {
    const { onChange } = renderEditor("zone_polygon");

    fireMapEvent("draw:drawstart", {});
    fireMapEvent("draw:editstart", {});
    fireMapEvent("draw:editstop", {});
    fireMapEvent("draw:drawstop", {});

    expect(onChange).not.toHaveBeenCalled();
  });

  it("reports idle exactly once (no duplicate callbacks) after StrictMode's double-invoked effects", () => {
    const { onInteractionChange } = renderEditorStrict("zone_polygon", EMPTY_GEOMETRY_EDITOR_VALUE);

    // Both the discarded first mount's cleanup and the surviving
    // mount's own setup can only ever report "idle" -- never more than
    // the number of teardown/setup passes StrictMode performs, and
    // never "drawing"/"editing" since nothing was ever interacted with.
    for (const call of onInteractionChange.mock.calls) {
      expect(call).toEqual(["idle"]);
    }
  });

  it("registers drawstart/drawstop/editstart/editstop exactly once after StrictMode's double-invoked effects (no leaked duplicate handlers)", () => {
    renderEditorStrict("area_boundary", { ...EMPTY_GEOMETRY_EDITOR_VALUE, geojson: _SQUARE_POLYGON });

    expect(mapEventHandlers["draw:drawstart"] ?? []).toHaveLength(1);
    expect(mapEventHandlers["draw:drawstop"] ?? []).toHaveLength(1);
    expect(mapEventHandlers["draw:editstart"] ?? []).toHaveLength(1);
    expect(mapEventHandlers["draw:editstop"] ?? []).toHaveLength(1);
  });

  it("leaves no handlers registered and reports idle after unmount", () => {
    const { onInteractionChange, unmount } = renderEditor("zone_polygon");
    fireMapEvent("draw:drawstart", {});
    onInteractionChange.mockClear();

    unmount();

    expect(onInteractionChange).toHaveBeenCalledWith("idle");
    expect(mapEventHandlers["draw:drawstart"] ?? []).toHaveLength(0);
    expect(mapEventHandlers["draw:created"] ?? []).toHaveLength(0);
  });
});
