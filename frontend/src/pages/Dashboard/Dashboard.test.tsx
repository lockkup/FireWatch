import { fireEvent, render, screen } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";
import { describe, expect, it, vi } from "vitest";

import { Dashboard } from "./Dashboard";

// Leaflet requires real browser layout (getBoundingClientRect, SVG
// getBBox) to register its vector layers, which jsdom does not provide.
// The map is stubbed out here since these tests exercise table→detail-panel
// selection, not the map itself.
vi.mock("../../components/MonitoringMapCard/MonitoringMapCard", () => ({
  MonitoringMapCard: () => null,
}));

// Wrapped in a MemoryRouter (Phase 4A) -- AppSidebar's Alert Center nav
// item is a real react-router NavLink, which requires router context
// even when Dashboard is rendered standalone like this. Dashboard's own
// content/behavior is otherwise completely unchanged.
function renderDashboard() {
  return render(
    <MemoryRouter>
      <Dashboard />
    </MemoryRouter>,
  );
}

describe("Dashboard", () => {
  it("renders the pilot area in both Thai and English", () => {
    renderDashboard();

    expect(screen.getAllByText(/อำเภอเฉลิมพระเกียรติ จังหวัดน่าน/).length).toBeGreaterThan(0);
    expect(screen.getByText("Chaloem Phra Kiat District, Nan Province")).toBeInTheDocument();
  });

  it("shows event details when a table row is selected", () => {
    renderDashboard();

    expect(screen.getByText("เลือกจุดบนแผนที่")).toBeInTheDocument();

    fireEvent.click(screen.getByText("เหตุไฟต้องสงสัยในเขตป่า"));

    expect(screen.getByText("มีแนวโน้มเป็นไฟป่า 87%")).toBeInTheDocument();
    expect(screen.queryByText("เลือกจุดบนแผนที่")).not.toBeInTheDocument();
  });
});
