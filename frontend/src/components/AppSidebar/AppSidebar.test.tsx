import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { MemoryRouter, useLocation } from "react-router-dom";
import { beforeEach, describe, expect, it, vi } from "vitest";

import * as authApi from "../../api/auth";
import type { Role } from "../../api/auth";
import { AuthProvider } from "../../auth/AuthContext";
import { AppSidebar } from "./AppSidebar";

vi.mock("../../api/auth");

const mockedAuthApi = vi.mocked(authApi);

function mockUser(role: Role) {
  return { user_id: 1, username: "somchai", email: null, role };
}

function LocationProbe() {
  const location = useLocation();
  return <div data-testid="location-probe">{location.pathname}</div>;
}

function renderSidebar(initialEntry: string, role: Role = "admin") {
  mockedAuthApi.fetchCurrentUser.mockResolvedValue(mockUser(role));
  return render(
    <MemoryRouter initialEntries={[initialEntry]}>
      <AuthProvider>
        <AppSidebar isOpen pilotAreaTh="พื้นที่ทดสอบ" />
        <LocationProbe />
      </AuthProvider>
    </MemoryRouter>,
  );
}

async function waitForSidebar() {
  await waitFor(() => expect(screen.getByText("ศูนย์แจ้งเตือนไฟป่า")).toBeInTheDocument());
}

function currentPath(): string {
  return screen.getByTestId("location-probe").textContent ?? "";
}

describe("AppSidebar navigation", () => {
  beforeEach(() => {
    mockedAuthApi.fetchCurrentUser.mockReset();
  });

  it("ภาพรวม is a real link to /", async () => {
    renderSidebar("/map");
    await waitForSidebar();
    const link = screen.getByText("ภาพรวม").closest("a");
    expect(link).toHaveAttribute("href", "/");
  });

  it("แผนที่เฝ้าระวัง is a real link to /map", async () => {
    renderSidebar("/");
    await waitForSidebar();
    const link = screen.getByText("แผนที่เฝ้าระวัง").closest("a");
    expect(link).toHaveAttribute("href", "/map");
  });

  it("จัดการเขตพื้นที่ is a real link to /monitoring-areas for admin/operator", async () => {
    for (const role of ["admin", "operator"] as const) {
      const { unmount } = renderSidebar("/", role);
      await waitForSidebar();
      const link = screen.getByText("จัดการเขตพื้นที่").closest("a");
      expect(link).toHaveAttribute("href", "/monitoring-areas");
      unmount();
    }
  });

  it("จัดการเขตพื้นที่ remains hidden for field_officer/viewer", async () => {
    for (const role of ["field_officer", "viewer"] as const) {
      const { unmount } = renderSidebar("/", role);
      await waitForSidebar();
      expect(screen.queryByText("จัดการเขตพื้นที่")).not.toBeInTheDocument();
      unmount();
    }
  });

  it("ศูนย์แจ้งเตือนไฟป่า is a real link to /alerts", async () => {
    renderSidebar("/");
    await waitForSidebar();
    const link = screen.getByText("ศูนย์แจ้งเตือนไฟป่า").closest("a");
    expect(link).toHaveAttribute("href", "/alerts");
  });

  it("navigates from /map back to / without a page reload", async () => {
    renderSidebar("/map");
    await waitForSidebar();
    expect(currentPath()).toBe("/map");
    fireEvent.click(screen.getByText("ภาพรวม"));
    expect(currentPath()).toBe("/");
  });

  it("navigates from /alerts back to / without a page reload", async () => {
    renderSidebar("/alerts");
    await waitForSidebar();
    expect(currentPath()).toBe("/alerts");
    fireEvent.click(screen.getByText("ภาพรวม"));
    expect(currentPath()).toBe("/");
  });

  it("navigates from /monitoring-areas back to / without a page reload", async () => {
    renderSidebar("/monitoring-areas");
    await waitForSidebar();
    expect(currentPath()).toBe("/monitoring-areas");
    fireEvent.click(screen.getByText("ภาพรวม"));
    expect(currentPath()).toBe("/");
  });

  it("round-trips dashboard -> map -> dashboard", async () => {
    renderSidebar("/");
    await waitForSidebar();
    fireEvent.click(screen.getByText("แผนที่เฝ้าระวัง"));
    expect(currentPath()).toBe("/map");
    fireEvent.click(screen.getByText("ภาพรวม"));
    expect(currentPath()).toBe("/");
  });

  it("round-trips map -> alerts -> map", async () => {
    renderSidebar("/map");
    await waitForSidebar();
    fireEvent.click(screen.getByText("ศูนย์แจ้งเตือนไฟป่า"));
    expect(currentPath()).toBe("/alerts");
    fireEvent.click(screen.getByText("แผนที่เฝ้าระวัง"));
    expect(currentPath()).toBe("/map");
  });

  it("keeps ศูนย์แจ้งเตือนไฟป่า active on an alert detail route", async () => {
    renderSidebar("/alerts/42");
    await waitForSidebar();
    const link = screen.getByText("ศูนย์แจ้งเตือนไฟป่า").closest("a");
    expect(link).toHaveAttribute("aria-current", "page");
  });

  it("keeps จัดการเขตพื้นที่ active on a monitoring-area descendant route", async () => {
    renderSidebar("/monitoring-areas/7/edit");
    await waitForSidebar();
    const link = screen.getByText("จัดการเขตพื้นที่").closest("a");
    expect(link).toHaveAttribute("aria-current", "page");
  });

  it("keeps จัดการเขตพื้นที่ active on a monitoring-zone descendant route", async () => {
    renderSidebar("/monitoring-zones/9/edit");
    await waitForSidebar();
    const link = screen.getByText("จัดการเขตพื้นที่").closest("a");
    expect(link).toHaveAttribute("aria-current", "page");
  });

  it("does not mark ภาพรวม active on a non-root route", async () => {
    renderSidebar("/map");
    await waitForSidebar();
    const link = screen.getByText("ภาพรวม").closest("a");
    expect(link).not.toHaveAttribute("aria-current");
  });

  it("marks exactly one routed sidebar destination active", async () => {
    renderSidebar("/monitoring-areas");
    await waitForSidebar();
    const activeLinks = screen
      .getAllByRole("link")
      .filter((element) => element.getAttribute("aria-current") === "page");
    expect(activeLinks).toHaveLength(1);
    expect(activeLinks[0]).toHaveTextContent("จัดการเขตพื้นที่");
  });

  it("renders unimplemented menu items as disabled", async () => {
    renderSidebar("/");
    await waitForSidebar();
    for (const label of ["เหตุการณ์ไฟ", "ประวัติจุดความร้อน", "การแจ้งเตือน", "ตั้งค่าระบบ"]) {
      const button = screen.getByText(label).closest("button");
      expect(button).toBeDisabled();
    }
  });

  it("disabled items cannot change the route when clicked", async () => {
    renderSidebar("/");
    await waitForSidebar();
    fireEvent.click(screen.getByText("เหตุการณ์ไฟ"));
    expect(currentPath()).toBe("/");
  });

  it("disabled items are rendered as buttons, never as anchors with a fake href", async () => {
    renderSidebar("/");
    await waitForSidebar();
    for (const label of ["เหตุการณ์ไฟ", "ประวัติจุดความร้อน", "การแจ้งเตือน", "ตั้งค่าระบบ"]) {
      expect(screen.getByText(label).closest("a")).not.toBeInTheDocument();
    }
  });

  it("preserves the existing Thai labels, icons, and menu ordering", async () => {
    renderSidebar("/");
    await waitForSidebar();
    const [mainNav] = screen.getAllByRole("navigation");
    const labels = Array.from(mainNav.querySelectorAll("a, button")).map((el) => el.textContent);
    expect(labels).toEqual([
      "ภาพรวม",
      "แผนที่เฝ้าระวัง",
      "เหตุการณ์ไฟ",
      "จัดการเขตพื้นที่",
      "ประวัติจุดความร้อน",
      "การแจ้งเตือน",
      "ศูนย์แจ้งเตือนไฟป่า",
    ]);
  });
});
