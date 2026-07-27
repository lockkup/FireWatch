import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";
import { beforeEach, describe, expect, it, vi } from "vitest";

import * as fireAlertsApi from "../../api/fireAlerts";
import type { FireAlert } from "../../api/fireAlerts";
import { ApiError } from "../../api/client";
import { AlertListPage } from "./AlertListPage";

vi.mock("../../api/fireAlerts", async () => {
  const actual = await vi.importActual<typeof fireAlertsApi>("../../api/fireAlerts");
  return { ...actual, listFireAlerts: vi.fn() };
});

const mockedListFireAlerts = vi.mocked(fireAlertsApi.listFireAlerts);

function alert(overrides: Partial<FireAlert> = {}): FireAlert {
  return {
    alert_id: 1,
    risk_evaluation_id: 1,
    hotspot_id: 1,
    monitoring_area_id: 1,
    zone_id: 1,
    alert_type: "fire_risk",
    severity: "high",
    risk_score: 80,
    alert_status: "open",
    generation_policy_version: "phase3c-v1",
    created_at: "2026-07-27T01:00:00",
    updated_at: "2026-07-27T01:00:00",
    acknowledged_at: null,
    acknowledged_by: null,
    resolved_at: null,
    resolved_by: null,
    ...overrides,
  };
}

function renderPage() {
  return render(
    <MemoryRouter>
      <AlertListPage />
    </MemoryRouter>,
  );
}

beforeEach(() => {
  mockedListFireAlerts.mockReset();
});

describe("AlertListPage", () => {
  it("shows a loading state while the request is pending", () => {
    mockedListFireAlerts.mockReturnValue(new Promise(() => undefined));
    renderPage();
    expect(screen.getByRole("status")).toBeInTheDocument();
  });

  it("shows an empty state when no alerts are returned", async () => {
    mockedListFireAlerts.mockResolvedValue([]);
    renderPage();
    await waitFor(() => expect(screen.getByText("ไม่พบการแจ้งเตือนที่ตรงกับเงื่อนไข")).toBeInTheDocument());
  });

  it("shows a safe error state with a retry button on failure", async () => {
    mockedListFireAlerts.mockRejectedValue(new ApiError(503, "Fire alert service is temporarily unavailable."));
    renderPage();

    await waitFor(() =>
      expect(screen.getByText("Fire alert service is temporarily unavailable.")).toBeInTheDocument(),
    );
    const retryButton = screen.getByRole("button", { name: "ลองใหม่อีกครั้ง" });
    expect(retryButton).toBeInTheDocument();

    mockedListFireAlerts.mockResolvedValue([alert()]);
    fireEvent.click(retryButton);
    await waitFor(() => expect(screen.getAllByText("#1").length).toBeGreaterThan(0));
  });

  it("renders a populated list, newest-first as returned by the backend", async () => {
    mockedListFireAlerts.mockResolvedValue([alert({ alert_id: 2 }), alert({ alert_id: 1 })]);
    renderPage();

    await waitFor(() => expect(screen.getAllByText("#2").length).toBeGreaterThan(0));
    const table = screen.getByRole("table");
    const rows = within(table).getAllByRole("row");
    // rows[0] is the header row.
    expect(within(rows[1]).getByText("#2")).toBeInTheDocument();
    expect(within(rows[2]).getByText("#1")).toBeInTheDocument();
  });

  it("shows critical severity with the expected Thai label", async () => {
    mockedListFireAlerts.mockResolvedValue([alert({ severity: "critical" })]);
    renderPage();
    await waitFor(() => expect(screen.getAllByText("วิกฤต").length).toBeGreaterThan(0));
  });

  it("shows high severity with the expected Thai label", async () => {
    mockedListFireAlerts.mockResolvedValue([alert({ severity: "high" })]);
    renderPage();
    await waitFor(() => expect(screen.getAllByText("สูง").length).toBeGreaterThan(0));
  });

  it.each([
    ["open", "ยังไม่รับทราบ"],
    ["acknowledged", "รับทราบแล้ว"],
    ["resolved", "ปิดเหตุแล้ว"],
  ] as const)("shows status %s with label %s", async (status, label) => {
    mockedListFireAlerts.mockResolvedValue([alert({ alert_status: status })]);
    renderPage();
    await waitFor(() => expect(screen.getAllByText(label).length).toBeGreaterThan(0));
  });

  it("does not send undefined/empty filters in the request", async () => {
    mockedListFireAlerts.mockResolvedValue([]);
    renderPage();
    await waitFor(() => expect(mockedListFireAlerts).toHaveBeenCalled());

    const [params] = mockedListFireAlerts.mock.calls[0];
    expect(params).toEqual({
      severity: undefined,
      alert_status: undefined,
      monitoring_area_id: undefined,
      zone_id: undefined,
      hotspot_id: undefined,
      created_from: undefined,
      created_to: undefined,
      skip: 0,
      limit: 20,
    });
  });

  it("resets pagination to skip=0 when a filter changes", async () => {
    mockedListFireAlerts.mockResolvedValue(
      Array.from({ length: 20 }, (_, index) => alert({ alert_id: index + 1, risk_evaluation_id: index + 1 })),
    );
    renderPage();
    await waitFor(() => expect(mockedListFireAlerts).toHaveBeenCalled());

    fireEvent.click(screen.getByRole("button", { name: "ถัดไป" }));
    await waitFor(() => {
      const lastCall = mockedListFireAlerts.mock.calls.at(-1)?.[0];
      expect(lastCall?.skip).toBe(20);
    });

    fireEvent.change(screen.getByLabelText("ระดับความรุนแรง"), { target: { value: "critical" } });
    await waitFor(() => {
      const lastCall = mockedListFireAlerts.mock.calls.at(-1)?.[0];
      expect(lastCall?.skip).toBe(0);
      expect(lastCall?.severity).toBe("critical");
    });
  });

  it("Previous is disabled at skip=0 and Next is disabled on a short page", async () => {
    mockedListFireAlerts.mockResolvedValue([alert()]);
    renderPage();
    await waitFor(() => expect(screen.getByRole("button", { name: "ก่อนหน้า" })).toBeDisabled());
    expect(screen.getByRole("button", { name: "ถัดไป" })).toBeDisabled();
  });

  it("Next is enabled when a full page is returned, and advances skip", async () => {
    mockedListFireAlerts.mockResolvedValue(
      Array.from({ length: 20 }, (_, index) => alert({ alert_id: index + 1, risk_evaluation_id: index + 1 })),
    );
    renderPage();
    await waitFor(() => expect(screen.getByRole("button", { name: "ถัดไป" })).not.toBeDisabled());

    fireEvent.click(screen.getByRole("button", { name: "ถัดไป" }));
    await waitFor(() => {
      const lastCall = mockedListFireAlerts.mock.calls.at(-1)?.[0];
      expect(lastCall?.skip).toBe(20);
    });
  });

  it("blocks the request and shows a validation message when the end time precedes the start time", async () => {
    mockedListFireAlerts.mockResolvedValue([]);
    renderPage();
    await waitFor(() => expect(mockedListFireAlerts).toHaveBeenCalledTimes(1));

    fireEvent.change(screen.getByLabelText("ตั้งแต่วันที่ (เวลาไทย)"), { target: { value: "2026-07-27T10:00" } });
    await waitFor(() => expect(mockedListFireAlerts).toHaveBeenCalledTimes(2));
    const callCountBeforeInvalidRange = mockedListFireAlerts.mock.calls.length;

    fireEvent.change(screen.getByLabelText("ถึงวันที่ (เวลาไทย)"), { target: { value: "2026-07-27T08:00" } });

    await waitFor(() =>
      expect(screen.getByText("ช่วงเวลาสิ้นสุดต้องไม่เกิดก่อนช่วงเวลาเริ่มต้น")).toBeInTheDocument(),
    );
    // The invalid range never triggers an additional request.
    expect(mockedListFireAlerts).toHaveBeenCalledTimes(callCountBeforeInvalidRange);
  });

  it("converts an inclusive Bangkok datetime range to the exact backend ISO format", async () => {
    mockedListFireAlerts.mockResolvedValue([]);
    renderPage();
    await waitFor(() => expect(mockedListFireAlerts).toHaveBeenCalledTimes(1));

    fireEvent.change(screen.getByLabelText("ตั้งแต่วันที่ (เวลาไทย)"), { target: { value: "2026-07-27T08:00" } });
    fireEvent.change(screen.getByLabelText("ถึงวันที่ (เวลาไทย)"), { target: { value: "2026-07-27T20:00" } });

    await waitFor(() => {
      const lastCall = mockedListFireAlerts.mock.calls.at(-1)?.[0];
      expect(lastCall?.created_from).toBe("2026-07-27T01:00:00");
      expect(lastCall?.created_to).toBe("2026-07-27T13:00:00");
    });
  });
});
