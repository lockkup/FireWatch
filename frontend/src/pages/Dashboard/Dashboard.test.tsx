import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";
import { describe, expect, it, vi } from "vitest";

import * as authApi from "../../api/auth";
import { AuthProvider } from "../../auth/AuthContext";
import { AlertNotificationProvider } from "../../notifications/AlertNotificationContext";
import { Dashboard } from "./Dashboard";

// Leaflet requires real browser layout (getBoundingClientRect, SVG
// getBBox) to register its vector layers, which jsdom does not provide.
// The map is stubbed out here since these tests exercise table→detail-panel
// selection, not the map itself.
vi.mock("../../components/MonitoringMapCard/MonitoringMapCard", () => ({
  MonitoringMapCard: () => null,
}));

vi.mock("../../api/auth");
vi.mock("../../api/fireAlertNotifications", () => ({
  getFireAlertSummary: vi.fn().mockResolvedValue({
    unseen_count: 0,
    active_count: 0,
    open_count: 0,
    critical_open_count: 0,
    latest_alert_id: null,
    last_changed_at: null,
    last_seen_alert_id: null,
  }),
  listFireAlertUpdates: vi.fn().mockResolvedValue({ items: [], next_after_alert_id: 0, has_more: false }),
  markFireAlertsSeen: vi.fn(),
}));

const mockedAuthApi = vi.mocked(authApi);
mockedAuthApi.fetchCurrentUser = vi.fn().mockResolvedValue({
  user_id: 1,
  username: "tester",
  email: null,
  role: "operator",
});

// Wrapped in a MemoryRouter + AuthProvider + AlertNotificationProvider
// (Phase 4A/4B) -- AppSidebar's Alert Center nav item is a real
// react-router NavLink, and TopHeader now renders the Phase 4B
// notification bell, both of which need this context even when
// Dashboard is rendered standalone like this. Dashboard's own
// content/behavior is otherwise completely unchanged.
function renderDashboard() {
  return render(
    <MemoryRouter>
      <AuthProvider>
        <AlertNotificationProvider>
          <Dashboard />
        </AlertNotificationProvider>
      </AuthProvider>
    </MemoryRouter>,
  );
}

describe("Dashboard", () => {
  it("renders the pilot area in both Thai and English", async () => {
    renderDashboard();

    await waitFor(() =>
      expect(screen.getAllByText(/อำเภอเฉลิมพระเกียรติ จังหวัดน่าน/).length).toBeGreaterThan(0),
    );
    expect(screen.getByText("Chaloem Phra Kiat District, Nan Province")).toBeInTheDocument();
  });

  it("shows event details when a table row is selected", async () => {
    renderDashboard();

    await waitFor(() => expect(screen.getByText("เลือกจุดบนแผนที่")).toBeInTheDocument());

    fireEvent.click(screen.getByText("เหตุไฟต้องสงสัยในเขตป่า"));

    expect(screen.getByText("มีแนวโน้มเป็นไฟป่า 87%")).toBeInTheDocument();
    expect(screen.queryByText("เลือกจุดบนแผนที่")).not.toBeInTheDocument();
  });
});
