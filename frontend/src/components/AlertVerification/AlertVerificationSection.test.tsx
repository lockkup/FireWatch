import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { ApiError } from "../../api/client";
import * as verificationsApi from "../../api/fireAlertVerifications";
import type { FireAlertVerification } from "../../api/fireAlertVerifications";
import { AlertVerificationSection } from "./AlertVerificationSection";

vi.mock("../../api/fireAlertVerifications", async () => {
  const actual = await vi.importActual<typeof verificationsApi>("../../api/fireAlertVerifications");
  return {
    ...actual,
    listFireAlertVerifications: vi.fn(),
    submitFireAlertVerification: vi.fn(),
    approveFireAlertVerification: vi.fn(),
    rejectFireAlertVerification: vi.fn(),
  };
});

const mockedList = vi.mocked(verificationsApi.listFireAlertVerifications);
const mockedSubmit = vi.mocked(verificationsApi.submitFireAlertVerification);
const mockedApprove = vi.mocked(verificationsApi.approveFireAlertVerification);
const mockedReject = vi.mocked(verificationsApi.rejectFireAlertVerification);

function verification(overrides: Partial<FireAlertVerification> = {}): FireAlertVerification {
  return {
    verification_id: 1,
    alert_id: 7,
    outcome: "confirmed_fire",
    observation_method: "field_visit",
    observed_at_utc: "2026-07-27T01:00:00",
    verification_note: null,
    review_status: "pending_review",
    submitted_by: 9,
    submitted_at: "2026-07-27T01:05:00",
    reviewed_by: null,
    reviewed_at: null,
    review_note: null,
    training_label_eligible: false,
    training_label: null,
    created_at: "2026-07-27T01:05:00",
    updated_at: "2026-07-27T01:05:00",
    ...overrides,
  };
}

/** A `datetime-local` value that is safely well in the past regardless
 * of the real system clock -- avoids the form's own "not unreasonably
 * in the future" validation without hardcoding a calendar year. */
function pastBangkokLocalValue(hoursAgo = 48): string {
  const past = new Date(Date.now() - hoursAgo * 60 * 60 * 1000);
  const pad = (value: number) => String(value).padStart(2, "0");
  return `${past.getUTCFullYear()}-${pad(past.getUTCMonth() + 1)}-${pad(past.getUTCDate())}T${pad(
    past.getUTCHours(),
  )}:${pad(past.getUTCMinutes())}`;
}

beforeEach(() => {
  mockedList.mockReset();
  mockedSubmit.mockReset();
  mockedApprove.mockReset();
  mockedReject.mockReset();
});

describe("AlertVerificationSection -- loading/rendering", () => {
  it("shows a loading state, then renders history", async () => {
    mockedList.mockResolvedValue([verification()]);
    render(<AlertVerificationSection alertId={7} role="operator" />);

    expect(screen.getByRole("status")).toBeInTheDocument();
    await waitFor(() => expect(screen.getByText("ยืนยันว่าเกิดไฟ")).toBeInTheDocument());
    expect(screen.getByText("ตรวจสอบในพื้นที่")).toBeInTheDocument();
    expect(screen.getByText("รอตรวจสอบ")).toBeInTheDocument();
  });

  it("shows the empty state when there is no history", async () => {
    mockedList.mockResolvedValue([]);
    render(<AlertVerificationSection alertId={7} role="operator" />);
    await waitFor(() =>
      expect(screen.getByText("ยังไม่มีประวัติการตรวจสอบสำหรับการแจ้งเตือนนี้")).toBeInTheDocument(),
    );
  });

  it("shows a recoverable error with retry on load failure, and recovers on retry", async () => {
    mockedList.mockRejectedValueOnce(
      new ApiError(503, "Fire alert verification service is temporarily unavailable."),
    );
    mockedList.mockResolvedValueOnce([]);
    render(<AlertVerificationSection alertId={7} role="operator" />);

    await waitFor(() => expect(screen.getByRole("alert")).toBeInTheDocument());
    expect(
      screen.getByText("Fire alert verification service is temporarily unavailable."),
    ).toBeInTheDocument();

    fireEvent.click(screen.getByRole("button", { name: "ลองใหม่อีกครั้ง" }));
    await waitFor(() =>
      expect(screen.getByText("ยังไม่มีประวัติการตรวจสอบสำหรับการแจ้งเตือนนี้")).toBeInTheDocument(),
    );
    expect(mockedList).toHaveBeenCalledTimes(2);
  });

  it("displays observed/submitted time converted to Asia/Bangkok", async () => {
    mockedList.mockResolvedValue([
      verification({ observed_at_utc: "2026-07-27T01:00:00", submitted_at: "2026-07-27T01:05:00" }),
    ]);
    render(<AlertVerificationSection alertId={7} role="operator" />);
    await waitFor(() => expect(screen.getByText("ยืนยันว่าเกิดไฟ")).toBeInTheDocument());
    // 01:00 UTC -> 08:00 Bangkok (+7)
    expect(screen.getAllByText(/08:00 น\./).length).toBeGreaterThan(0);
  });

  it("renders verification history in the exact order returned by the backend", async () => {
    mockedList.mockResolvedValue([
      verification({ verification_id: 3, outcome: "no_fire", review_status: "rejected" }),
      verification({ verification_id: 1, outcome: "confirmed_fire", review_status: "rejected" }),
      verification({ verification_id: 2, outcome: "inconclusive", review_status: "rejected" }),
    ]);
    render(<AlertVerificationSection alertId={7} role="viewer" />);
    await waitFor(() => expect(screen.getAllByRole("listitem")).toHaveLength(3));
    const items = screen.getAllByRole("listitem");
    expect(items[0]).toHaveTextContent("ยืนยันว่าไม่เกิดไฟ");
    expect(items[1]).toHaveTextContent("ยืนยันว่าเกิดไฟ");
    expect(items[2]).toHaveTextContent("ยังสรุปไม่ได้");
  });

  it("shows training-label eligibility text for an approved+confirmed_fire record", async () => {
    mockedList.mockResolvedValue([
      verification({ review_status: "approved", training_label_eligible: true, training_label: "positive" }),
    ]);
    render(<AlertVerificationSection alertId={7} role="viewer" />);
    await waitFor(() => expect(screen.getByText("ใช้เป็นข้อมูลยืนยันว่าเกิดไฟได้")).toBeInTheDocument());
  });

  it("shows not-yet-eligible training-label text for a pending record", async () => {
    mockedList.mockResolvedValue([verification({ review_status: "pending_review", training_label: null })]);
    render(<AlertVerificationSection alertId={7} role="viewer" />);
    await waitFor(() => expect(screen.getByText("ยังไม่ใช้เป็นข้อมูลฝึก AI")).toBeInTheDocument());
  });
});

describe("AlertVerificationSection -- role-based controls", () => {
  it("viewer sees history only -- no submit form, no review buttons", async () => {
    mockedList.mockResolvedValue([verification()]);
    render(<AlertVerificationSection alertId={7} role="viewer" />);
    await waitFor(() => expect(screen.getByText("ยืนยันว่าเกิดไฟ")).toBeInTheDocument());

    expect(screen.queryByRole("button", { name: "ส่งผลการตรวจสอบ" })).not.toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "อนุมัติ" })).not.toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "ปฏิเสธ" })).not.toBeInTheDocument();
  });

  it("field_officer can submit but never sees review buttons on a pending record", async () => {
    mockedList.mockResolvedValue([verification({ review_status: "pending_review" })]);
    render(<AlertVerificationSection alertId={7} role="field_officer" />);
    await waitFor(() => expect(screen.getByText("รอตรวจสอบ")).toBeInTheDocument());

    expect(screen.queryByRole("button", { name: "อนุมัติ" })).not.toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "ปฏิเสธ" })).not.toBeInTheDocument();
  });

  it("field_officer sees the submit form when no active verification exists", async () => {
    mockedList.mockResolvedValue([]);
    render(<AlertVerificationSection alertId={7} role="field_officer" />);
    await waitFor(() =>
      expect(screen.getByRole("button", { name: "ส่งผลการตรวจสอบ" })).toBeInTheDocument(),
    );
  });

  it.each(["admin", "operator"] as const)(
    "role=%s sees both approve and reject buttons on a pending record",
    async (role) => {
      mockedList.mockResolvedValue([verification({ review_status: "pending_review" })]);
      render(<AlertVerificationSection alertId={7} role={role} />);
      await waitFor(() => expect(screen.getByRole("button", { name: "อนุมัติ" })).toBeInTheDocument());
      expect(screen.getByRole("button", { name: "ปฏิเสธ" })).toBeInTheDocument();
    },
  );

  it.each(["admin", "operator"] as const)(
    "role=%s never sees review buttons on an approved or rejected record",
    async (role) => {
      mockedList.mockResolvedValue([verification({ review_status: "approved" })]);
      render(<AlertVerificationSection alertId={7} role={role} />);
      await waitFor(() => expect(screen.getByText("อนุมัติแล้ว")).toBeInTheDocument());
      expect(screen.queryByRole("button", { name: "อนุมัติ" })).not.toBeInTheDocument();
      expect(screen.queryByRole("button", { name: "ปฏิเสธ" })).not.toBeInTheDocument();
    },
  );
});

describe("AlertVerificationSection -- submission gating", () => {
  it("shows the submit form when there is no verification history", async () => {
    mockedList.mockResolvedValue([]);
    render(<AlertVerificationSection alertId={7} role="operator" />);
    await waitFor(() =>
      expect(screen.getByRole("button", { name: "ส่งผลการตรวจสอบ" })).toBeInTheDocument(),
    );
  });

  it("hides the submit form when a pending_review record exists", async () => {
    mockedList.mockResolvedValue([verification({ review_status: "pending_review" })]);
    render(<AlertVerificationSection alertId={7} role="operator" />);
    await waitFor(() => expect(screen.getByText("รอตรวจสอบ")).toBeInTheDocument());
    expect(screen.queryByRole("button", { name: "ส่งผลการตรวจสอบ" })).not.toBeInTheDocument();
  });

  it("hides the submit form when an approved record exists", async () => {
    mockedList.mockResolvedValue([verification({ review_status: "approved" })]);
    render(<AlertVerificationSection alertId={7} role="operator" />);
    await waitFor(() => expect(screen.getByText("อนุมัติแล้ว")).toBeInTheDocument());
    expect(screen.queryByRole("button", { name: "ส่งผลการตรวจสอบ" })).not.toBeInTheDocument();
  });

  it("shows the submit form again when every existing record is rejected", async () => {
    mockedList.mockResolvedValue([verification({ review_status: "rejected" })]);
    render(<AlertVerificationSection alertId={7} role="operator" />);
    await waitFor(() =>
      expect(screen.getByRole("button", { name: "ส่งผลการตรวจสอบ" })).toBeInTheDocument(),
    );
  });
});

describe("AlertVerificationSection -- submission flow", () => {
  it("submits successfully, clears the form, shows success, and refreshes history", async () => {
    // Second load intentionally still resolves with no active record (an
    // empty list) so the form remains mounted afterward -- this is what
    // lets the test observe that its own fields were cleared, distinct
    // from the "hides the submit form" gating behavior covered above.
    mockedList.mockResolvedValueOnce([]).mockResolvedValueOnce([]);
    mockedSubmit.mockResolvedValue(verification());
    render(<AlertVerificationSection alertId={7} role="operator" />);
    await waitFor(() =>
      expect(screen.getByRole("button", { name: "ส่งผลการตรวจสอบ" })).toBeInTheDocument(),
    );

    fireEvent.change(screen.getByLabelText(/ผลการตรวจสอบ/), { target: { value: "confirmed_fire" } });
    fireEvent.change(screen.getByLabelText(/วิธีตรวจสอบ/), { target: { value: "field_visit" } });
    fireEvent.change(screen.getByLabelText(/เวลาที่ตรวจพบ/), {
      target: { value: pastBangkokLocalValue() },
    });
    fireEvent.click(screen.getByRole("button", { name: "ส่งผลการตรวจสอบ" }));

    await waitFor(() => expect(mockedSubmit).toHaveBeenCalledTimes(1));
    expect(mockedSubmit).toHaveBeenCalledWith(
      7,
      expect.objectContaining({
        outcome: "confirmed_fire",
        observation_method: "field_visit",
        verification_note: null,
      }),
    );
    await waitFor(() => expect(screen.getByText("บันทึกผลการตรวจสอบเรียบร้อยแล้ว")).toBeInTheDocument());
    expect(mockedList).toHaveBeenCalledTimes(2);

    const observedAtInput = screen.getByLabelText(/เวลาที่ตรวจพบ/) as HTMLInputElement;
    expect(observedAtInput.value).toBe("");
  });

  it("rejects an empty required field before calling the API", async () => {
    mockedList.mockResolvedValue([]);
    render(<AlertVerificationSection alertId={7} role="operator" />);
    await waitFor(() =>
      expect(screen.getByRole("button", { name: "ส่งผลการตรวจสอบ" })).toBeInTheDocument(),
    );

    fireEvent.click(screen.getByRole("button", { name: "ส่งผลการตรวจสอบ" }));

    expect(screen.getByText("กรุณาเลือกผลการตรวจสอบ")).toBeInTheDocument();
    expect(mockedSubmit).not.toHaveBeenCalled();
  });

  it("prevents double submission while a request is pending", async () => {
    mockedList.mockResolvedValue([]);
    let resolveSubmit: (value: FireAlertVerification) => void = () => undefined;
    mockedSubmit.mockReturnValue(
      new Promise((resolve) => {
        resolveSubmit = resolve;
      }),
    );
    render(<AlertVerificationSection alertId={7} role="operator" />);
    await waitFor(() =>
      expect(screen.getByRole("button", { name: "ส่งผลการตรวจสอบ" })).toBeInTheDocument(),
    );

    fireEvent.change(screen.getByLabelText(/ผลการตรวจสอบ/), { target: { value: "confirmed_fire" } });
    fireEvent.change(screen.getByLabelText(/วิธีตรวจสอบ/), { target: { value: "field_visit" } });
    fireEvent.change(screen.getByLabelText(/เวลาที่ตรวจพบ/), {
      target: { value: pastBangkokLocalValue() },
    });

    const submitButton = screen.getByRole("button", { name: "ส่งผลการตรวจสอบ" });
    fireEvent.click(submitButton);
    fireEvent.click(submitButton);

    expect(mockedSubmit).toHaveBeenCalledTimes(1);
    resolveSubmit(verification());
  });

  it("on a 409 duplicate-active conflict, shows a safe message and refreshes history", async () => {
    mockedList.mockResolvedValueOnce([]).mockResolvedValueOnce([verification()]);
    mockedSubmit.mockRejectedValue(
      new ApiError(409, "A pending or approved verification already exists for this alert."),
    );
    render(<AlertVerificationSection alertId={7} role="operator" />);
    await waitFor(() =>
      expect(screen.getByRole("button", { name: "ส่งผลการตรวจสอบ" })).toBeInTheDocument(),
    );

    fireEvent.change(screen.getByLabelText(/ผลการตรวจสอบ/), { target: { value: "confirmed_fire" } });
    fireEvent.change(screen.getByLabelText(/วิธีตรวจสอบ/), { target: { value: "field_visit" } });
    fireEvent.change(screen.getByLabelText(/เวลาที่ตรวจพบ/), {
      target: { value: pastBangkokLocalValue() },
    });
    fireEvent.click(screen.getByRole("button", { name: "ส่งผลการตรวจสอบ" }));

    await waitFor(() =>
      expect(
        screen.getByText(
          "มีการตรวจสอบที่รอดำเนินการหรืออนุมัติแล้วอยู่สำหรับการแจ้งเตือนนี้ ระบบได้โหลดข้อมูลล่าสุดให้แล้ว",
        ),
      ).toBeInTheDocument(),
    );
    expect(
      screen.queryByText("A pending or approved verification already exists for this alert."),
    ).not.toBeInTheDocument();
    expect(mockedList).toHaveBeenCalledTimes(2);
  });
});

describe("AlertVerificationSection -- approve/reject workflow", () => {
  it("approve flow: opens the dialog, confirms, calls the API, shows success, and refreshes", async () => {
    mockedList
      .mockResolvedValueOnce([verification({ review_status: "pending_review" })])
      .mockResolvedValueOnce([verification({ review_status: "approved" })]);
    mockedApprove.mockResolvedValue(verification({ review_status: "approved" }));
    render(<AlertVerificationSection alertId={7} role="operator" />);
    await waitFor(() => expect(screen.getByRole("button", { name: "อนุมัติ" })).toBeInTheDocument());

    fireEvent.click(screen.getByRole("button", { name: "อนุมัติ" }));
    const dialog = screen.getByRole("dialog");
    fireEvent.click(within(dialog).getByRole("button", { name: "อนุมัติ" }));

    await waitFor(() => expect(mockedApprove).toHaveBeenCalledWith(7, 1, { review_note: null }));
    await waitFor(() =>
      expect(screen.getByText("อนุมัติผลการตรวจสอบเรียบร้อยแล้ว")).toBeInTheDocument(),
    );
    expect(screen.queryByRole("dialog")).not.toBeInTheDocument();
    expect(mockedList).toHaveBeenCalledTimes(2);
  });

  it("reject requires a nonblank reason before calling the API", async () => {
    mockedList.mockResolvedValue([verification({ review_status: "pending_review" })]);
    render(<AlertVerificationSection alertId={7} role="admin" />);
    await waitFor(() => expect(screen.getByRole("button", { name: "ปฏิเสธ" })).toBeInTheDocument());

    fireEvent.click(screen.getByRole("button", { name: "ปฏิเสธ" }));
    const dialog = screen.getByRole("dialog");
    fireEvent.click(within(dialog).getByRole("button", { name: "ปฏิเสธ" }));

    expect(screen.getByText("กรุณาระบุเหตุผลการปฏิเสธ")).toBeInTheDocument();
    expect(mockedReject).not.toHaveBeenCalled();
  });

  it("reject succeeds with a nonblank reason and refreshes history", async () => {
    mockedList
      .mockResolvedValueOnce([verification({ review_status: "pending_review" })])
      .mockResolvedValueOnce([verification({ review_status: "rejected" })]);
    mockedReject.mockResolvedValue(verification({ review_status: "rejected" }));
    render(<AlertVerificationSection alertId={7} role="admin" />);
    await waitFor(() => expect(screen.getByRole("button", { name: "ปฏิเสธ" })).toBeInTheDocument());

    fireEvent.click(screen.getByRole("button", { name: "ปฏิเสธ" }));
    const dialog = screen.getByRole("dialog");
    fireEvent.change(within(dialog).getByLabelText(/เหตุผลการปฏิเสธ/), {
      target: { value: "ไม่มีหลักฐานเพียงพอ" },
    });
    fireEvent.click(within(dialog).getByRole("button", { name: "ปฏิเสธ" }));

    await waitFor(() =>
      expect(mockedReject).toHaveBeenCalledWith(7, 1, { review_note: "ไม่มีหลักฐานเพียงพอ" }),
    );
    await waitFor(() =>
      expect(screen.getByText("ปฏิเสธผลการตรวจสอบเรียบร้อยแล้ว")).toBeInTheDocument(),
    );
  });

  it("preserves entered reject text and shows an inline error on a non-409 mutation failure", async () => {
    mockedList.mockResolvedValue([verification({ review_status: "pending_review" })]);
    mockedReject.mockRejectedValue(new ApiError(422, "review_note must not be blank"));
    render(<AlertVerificationSection alertId={7} role="admin" />);
    await waitFor(() => expect(screen.getByRole("button", { name: "ปฏิเสธ" })).toBeInTheDocument());

    fireEvent.click(screen.getByRole("button", { name: "ปฏิเสธ" }));
    const dialog = screen.getByRole("dialog");
    const reasonField = within(dialog).getByLabelText(/เหตุผลการปฏิเสธ/) as HTMLTextAreaElement;
    fireEvent.change(reasonField, { target: { value: "เหตุผลของฉัน" } });
    fireEvent.click(within(dialog).getByRole("button", { name: "ปฏิเสธ" }));

    await waitFor(() => expect(screen.getByText("review_note must not be blank")).toBeInTheDocument());
    expect(reasonField.value).toBe("เหตุผลของฉัน");
    expect(screen.getByRole("dialog")).toBeInTheDocument();
  });

  it("on a 409 review conflict, closes the dialog, shows a safe Thai message, and refreshes history", async () => {
    mockedList
      .mockResolvedValueOnce([verification({ review_status: "pending_review" })])
      .mockResolvedValueOnce([verification({ review_status: "approved" })]);
    mockedApprove.mockRejectedValue(
      new ApiError(409, "cannot review a verification with status 'approved'."),
    );
    render(<AlertVerificationSection alertId={7} role="operator" />);
    await waitFor(() => expect(screen.getByRole("button", { name: "อนุมัติ" })).toBeInTheDocument());

    fireEvent.click(screen.getByRole("button", { name: "อนุมัติ" }));
    const dialog = screen.getByRole("dialog");
    fireEvent.click(within(dialog).getByRole("button", { name: "อนุมัติ" }));

    await waitFor(() => expect(screen.queryByRole("dialog")).not.toBeInTheDocument());
    await waitFor(() =>
      expect(screen.getByText("รายการนี้ถูกตรวจสอบไปแล้ว ระบบได้โหลดข้อมูลล่าสุดให้แล้ว")).toBeInTheDocument(),
    );
    expect(
      screen.queryByText("cannot review a verification with status 'approved'."),
    ).not.toBeInTheDocument();
    expect(mockedList).toHaveBeenCalledTimes(2);
  });

  it("the review dialog can be cancelled without calling the API", async () => {
    mockedList.mockResolvedValue([verification({ review_status: "pending_review" })]);
    render(<AlertVerificationSection alertId={7} role="admin" />);
    await waitFor(() => expect(screen.getByRole("button", { name: "อนุมัติ" })).toBeInTheDocument());

    fireEvent.click(screen.getByRole("button", { name: "อนุมัติ" }));
    const dialog = screen.getByRole("dialog");
    fireEvent.click(within(dialog).getByRole("button", { name: "ยกเลิก" }));

    expect(screen.queryByRole("dialog")).not.toBeInTheDocument();
    expect(mockedApprove).not.toHaveBeenCalled();
  });
});

describe("AlertVerificationSection -- stale response protection", () => {
  it("an older in-flight response never overwrites a newer one after alertId changes", async () => {
    let resolveFirst: (value: FireAlertVerification[]) => void = () => undefined;
    let resolveSecond: (value: FireAlertVerification[]) => void = () => undefined;
    mockedList
      .mockImplementationOnce(
        () =>
          new Promise((resolve) => {
            resolveFirst = resolve;
          }),
      )
      .mockImplementationOnce(
        () =>
          new Promise((resolve) => {
            resolveSecond = resolve;
          }),
      );

    const { rerender } = render(<AlertVerificationSection alertId={7} role="operator" />);
    rerender(<AlertVerificationSection alertId={8} role="operator" />);

    resolveSecond([verification({ verification_id: 2, outcome: "no_fire" })]);
    await waitFor(() => expect(screen.getByText("ยืนยันว่าไม่เกิดไฟ")).toBeInTheDocument());

    resolveFirst([verification({ verification_id: 1, outcome: "confirmed_fire" })]);
    await new Promise((resolve) => setTimeout(resolve, 0));

    expect(screen.queryByText("ยืนยันว่าเกิดไฟ")).not.toBeInTheDocument();
    expect(screen.getByText("ยืนยันว่าไม่เกิดไฟ")).toBeInTheDocument();
  });
});

describe("AlertVerificationSection -- accessibility", () => {
  it("every submit-form field has an explicit accessible label", async () => {
    mockedList.mockResolvedValue([]);
    render(<AlertVerificationSection alertId={7} role="operator" />);
    await waitFor(() =>
      expect(screen.getByRole("button", { name: "ส่งผลการตรวจสอบ" })).toBeInTheDocument(),
    );

    expect(screen.getByLabelText(/ผลการตรวจสอบ/)).toBeInTheDocument();
    expect(screen.getByLabelText(/วิธีตรวจสอบ/)).toBeInTheDocument();
    expect(screen.getByLabelText(/เวลาที่ตรวจพบ/)).toBeInTheDocument();
    expect(screen.getByLabelText(/บันทึกเพิ่มเติม/)).toBeInTheDocument();
  });

  it("has no file, camera, or geolocation input anywhere in the DOM", async () => {
    mockedList.mockResolvedValue([verification({ review_status: "pending_review" })]);
    const { container } = render(<AlertVerificationSection alertId={7} role="admin" />);
    await waitFor(() => expect(screen.getByRole("button", { name: "อนุมัติ" })).toBeInTheDocument());

    expect(container.querySelector('input[type="file"]')).toBeNull();
    expect(container.querySelector("video")).toBeNull();
  });
});
