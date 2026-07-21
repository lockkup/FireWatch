import { fireEvent, render, screen } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";

import { Dashboard } from "./Dashboard";

// Leaflet requires real browser layout (getBoundingClientRect, SVG
// getBBox) to register its vector layers, which jsdom does not provide.
// The map is stubbed out here since these tests exercise table→detail-panel
// selection, not the map itself.
vi.mock("../../components/MonitoringMapCard/MonitoringMapCard", () => ({
  MonitoringMapCard: () => null,
}));

describe("Dashboard", () => {
  it("renders the pilot area in both Thai and English", () => {
    render(<Dashboard />);

    expect(screen.getAllByText(/อำเภอเฉลิมพระเกียรติ จังหวัดน่าน/).length).toBeGreaterThan(0);
    expect(screen.getByText("Chaloem Phra Kiat District, Nan Province")).toBeInTheDocument();
  });

  it("shows event details when a table row is selected", () => {
    render(<Dashboard />);

    expect(screen.getByText("เลือกจุดบนแผนที่")).toBeInTheDocument();

    fireEvent.click(screen.getByText("เหตุไฟต้องสงสัยในเขตป่า"));

    expect(screen.getByText("มีแนวโน้มเป็นไฟป่า 87%")).toBeInTheDocument();
    expect(screen.queryByText("เลือกจุดบนแผนที่")).not.toBeInTheDocument();
  });
});
