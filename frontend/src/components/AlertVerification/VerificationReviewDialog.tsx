import { useEffect, useRef, useState } from "react";

import type { FireAlertVerification } from "../../api/fireAlertVerifications";
import { IconClose } from "../icons/Icons";
import { VERIFICATION_OUTCOME_LABELS_TH } from "../../pages/Alerts/fireAlertPresentation";
import { VERIFICATION_NOTE_MAX_LENGTH } from "./VerificationSubmitForm";
import styles from "./AlertVerificationSection.module.css";

export type ReviewAction = "approve" | "reject";

interface VerificationReviewDialogProps {
  verification: FireAlertVerification;
  action: ReviewAction;
  isSubmitting: boolean;
  error: string | null;
  onConfirm: (reviewNote: string | null) => void;
  onCancel: () => void;
}

/** Same accessible modal pattern as ../ConfirmDialog/ConfirmDialog.tsx
 * (focus trap, Esc to close, backdrop click to close) plus a review-note
 * textarea ConfirmDialog has no room for -- optional for approve,
 * required nonblank for reject (Phase 4F2 section I). Entered text is
 * never cleared on a failed confirm; only onCancel/a successful confirm
 * unmounts this dialog. */
export function VerificationReviewDialog({
  verification,
  action,
  isSubmitting,
  error,
  onConfirm,
  onCancel,
}: VerificationReviewDialogProps) {
  const [note, setNote] = useState("");
  const [validationError, setValidationError] = useState<string | null>(null);
  const dialogRef = useRef<HTMLDivElement>(null);
  const confirmButtonRef = useRef<HTMLButtonElement>(null);
  const previouslyFocusedElementRef = useRef<HTMLElement | null>(null);

  useEffect(() => {
    previouslyFocusedElementRef.current = document.activeElement as HTMLElement | null;
    confirmButtonRef.current?.focus();
    return () => {
      previouslyFocusedElementRef.current?.focus();
    };
  }, []);

  useEffect(() => {
    function handleKeyDown(event: KeyboardEvent) {
      if (event.key === "Escape") {
        onCancel();
        return;
      }
      if (event.key !== "Tab" || !dialogRef.current) {
        return;
      }
      const focusable = dialogRef.current.querySelectorAll<HTMLElement>(
        'button:not([disabled]), textarea:not([disabled]), [href], input:not([disabled]), [tabindex]:not([tabindex="-1"])',
      );
      if (focusable.length === 0) {
        return;
      }
      const first = focusable[0];
      const last = focusable[focusable.length - 1];
      if (event.shiftKey && document.activeElement === first) {
        event.preventDefault();
        last.focus();
      } else if (!event.shiftKey && document.activeElement === last) {
        event.preventDefault();
        first.focus();
      }
    }
    document.addEventListener("keydown", handleKeyDown);
    return () => document.removeEventListener("keydown", handleKeyDown);
  }, [onCancel]);

  function handleConfirmClick() {
    if (isSubmitting) {
      return;
    }
    if (action === "reject" && note.trim() === "") {
      setValidationError("กรุณาระบุเหตุผลการปฏิเสธ");
      return;
    }
    setValidationError(null);
    onConfirm(note.trim() === "" ? null : note);
  }

  const title = action === "approve" ? "ยืนยันการอนุมัติผลการตรวจสอบ" : "ยืนยันการปฏิเสธผลการตรวจสอบ";
  const confirmLabel = action === "approve" ? "อนุมัติ" : "ปฏิเสธ";

  return (
    <div
      className={styles.backdrop}
      onClick={(event) => {
        if (event.target === event.currentTarget && !isSubmitting) {
          onCancel();
        }
      }}
    >
      <div
        ref={dialogRef}
        className={styles.dialog}
        role="dialog"
        aria-modal="true"
        aria-labelledby="verificationReviewDialogTitle"
        aria-describedby="verificationReviewDialogMessage"
      >
        <div className={styles.dialogHeader}>
          <h2 id="verificationReviewDialogTitle" className={styles.dialogTitle}>
            {title}
          </h2>
          <button
            type="button"
            className={styles.closeButton}
            onClick={onCancel}
            aria-label="ปิด"
            disabled={isSubmitting}
          >
            <IconClose className={styles.closeIcon} />
          </button>
        </div>

        <p id="verificationReviewDialogMessage" className={styles.dialogMessage}>
          ผลการตรวจสอบ #{verification.verification_id}: {VERIFICATION_OUTCOME_LABELS_TH[verification.outcome]}
        </p>

        <div className={styles.field}>
          <label htmlFor="review-note" className={styles.label}>
            {action === "reject" ? (
              <>
                เหตุผลการปฏิเสธ <span className={styles.required}>(จำเป็น)</span>
              </>
            ) : (
              "บันทึกการตรวจทาน (ไม่บังคับ)"
            )}
          </label>
          <textarea
            id="review-note"
            className={styles.textarea}
            value={note}
            onChange={(event) => setNote(event.target.value)}
            disabled={isSubmitting}
            maxLength={VERIFICATION_NOTE_MAX_LENGTH}
            rows={3}
            required={action === "reject"}
          />
        </div>

        {validationError && (
          <div className={styles.formError} role="alert">
            {validationError}
          </div>
        )}
        {error && (
          <div className={styles.formError} role="alert">
            {error}
          </div>
        )}

        <div className={styles.dialogActions}>
          <button
            type="button"
            className={styles.secondaryButton}
            onClick={onCancel}
            disabled={isSubmitting}
          >
            ยกเลิก
          </button>
          <button
            ref={confirmButtonRef}
            type="button"
            className={styles.primaryButton}
            onClick={handleConfirmClick}
            disabled={isSubmitting}
          >
            {isSubmitting ? "กำลังดำเนินการ…" : confirmLabel}
          </button>
        </div>
      </div>
    </div>
  );
}
