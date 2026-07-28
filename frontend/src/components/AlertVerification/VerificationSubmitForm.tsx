import { useState, type FormEvent } from "react";

import type {
  FireAlertVerificationObservationMethod,
  FireAlertVerificationOutcome,
  SubmitFireAlertVerificationRequest,
} from "../../api/fireAlertVerifications";
import {
  VERIFICATION_OBSERVATION_METHOD_LABELS_TH,
  VERIFICATION_OUTCOME_LABELS_TH,
} from "../../pages/Alerts/fireAlertPresentation";
import { bangkokLocalInputToUtcIso } from "../../utils/dateTime";
import styles from "./AlertVerificationSection.module.css";

/** Matches backend FIRE_ALERT_VERIFICATION_NOTE_MAX_LENGTH exactly
 * (backend/app/core/constants.py) -- verification_note and review_note
 * share this one bound. */
export const VERIFICATION_NOTE_MAX_LENGTH = 1000;

const FUTURE_TOLERANCE_MS = 5 * 60 * 1000;

const OUTCOME_OPTIONS: FireAlertVerificationOutcome[] = ["confirmed_fire", "no_fire", "inconclusive"];
const OBSERVATION_METHOD_OPTIONS: FireAlertVerificationObservationMethod[] = [
  "field_visit",
  "phone_report",
  "remote_review",
  "other",
];

interface VerificationSubmitFormProps {
  disabled: boolean;
  onSubmit: (payload: SubmitFireAlertVerificationRequest) => Promise<void>;
}

export function VerificationSubmitForm({ disabled, onSubmit }: VerificationSubmitFormProps) {
  const [outcome, setOutcome] = useState<FireAlertVerificationOutcome | "">("");
  const [observationMethod, setObservationMethod] = useState<FireAlertVerificationObservationMethod | "">(
    "",
  );
  const [observedAtLocal, setObservedAtLocal] = useState("");
  const [note, setNote] = useState("");
  const [validationError, setValidationError] = useState<string | null>(null);
  const [submitError, setSubmitError] = useState<string | null>(null);
  const [isSubmitting, setSubmitting] = useState(false);

  const isBusy = isSubmitting || disabled;

  async function handleSubmit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (isBusy) {
      return;
    }

    if (!outcome) {
      setValidationError("กรุณาเลือกผลการตรวจสอบ");
      return;
    }
    if (!observationMethod) {
      setValidationError("กรุณาเลือกวิธีตรวจสอบ");
      return;
    }
    if (!observedAtLocal) {
      setValidationError("กรุณาระบุเวลาที่ตรวจพบ");
      return;
    }
    const observedAtUtc = bangkokLocalInputToUtcIso(observedAtLocal);
    if (!observedAtUtc) {
      setValidationError("เวลาที่ตรวจพบไม่ถูกต้อง");
      return;
    }
    if (new Date(`${observedAtUtc}Z`).getTime() - Date.now() > FUTURE_TOLERANCE_MS) {
      setValidationError("เวลาที่ตรวจพบต้องไม่เป็นเวลาในอนาคต");
      return;
    }
    if (note.length > VERIFICATION_NOTE_MAX_LENGTH) {
      setValidationError(`บันทึกต้องมีความยาวไม่เกิน ${VERIFICATION_NOTE_MAX_LENGTH} ตัวอักษร`);
      return;
    }

    setValidationError(null);
    setSubmitError(null);
    setSubmitting(true);
    try {
      await onSubmit({
        outcome,
        observation_method: observationMethod,
        observed_at_utc: observedAtUtc,
        verification_note: note.trim() === "" ? null : note,
      });
      setOutcome("");
      setObservationMethod("");
      setObservedAtLocal("");
      setNote("");
    } catch (caught) {
      setSubmitError(caught instanceof Error ? caught.message : "เกิดข้อผิดพลาด กรุณาลองใหม่อีกครั้ง");
    } finally {
      setSubmitting(false);
    }
  }

  return (
    <form
      className={styles.form}
      onSubmit={handleSubmit}
      aria-label="แบบฟอร์มส่งข้อมูลตรวจสอบภาคสนาม"
      noValidate
    >
      <div className={styles.formGrid}>
        <div className={styles.field}>
          <label htmlFor="verification-outcome" className={styles.label}>
            ผลการตรวจสอบ <span className={styles.required}>(จำเป็น)</span>
          </label>
          <select
            id="verification-outcome"
            className={styles.select}
            value={outcome}
            onChange={(event) => setOutcome(event.target.value as FireAlertVerificationOutcome | "")}
            disabled={isBusy}
            required
          >
            <option value="">เลือกผลการตรวจสอบ</option>
            {OUTCOME_OPTIONS.map((value) => (
              <option key={value} value={value}>
                {VERIFICATION_OUTCOME_LABELS_TH[value]}
              </option>
            ))}
          </select>
        </div>

        <div className={styles.field}>
          <label htmlFor="verification-method" className={styles.label}>
            วิธีตรวจสอบ <span className={styles.required}>(จำเป็น)</span>
          </label>
          <select
            id="verification-method"
            className={styles.select}
            value={observationMethod}
            onChange={(event) =>
              setObservationMethod(event.target.value as FireAlertVerificationObservationMethod | "")
            }
            disabled={isBusy}
            required
          >
            <option value="">เลือกวิธีตรวจสอบ</option>
            {OBSERVATION_METHOD_OPTIONS.map((value) => (
              <option key={value} value={value}>
                {VERIFICATION_OBSERVATION_METHOD_LABELS_TH[value]}
              </option>
            ))}
          </select>
        </div>

        <div className={styles.field}>
          <label htmlFor="verification-observed-at" className={styles.label}>
            เวลาที่ตรวจพบ (เวลาไทย) <span className={styles.required}>(จำเป็น)</span>
          </label>
          <input
            id="verification-observed-at"
            className={styles.input}
            type="datetime-local"
            value={observedAtLocal}
            onChange={(event) => setObservedAtLocal(event.target.value)}
            disabled={isBusy}
            required
          />
        </div>

        <div className={styles.fieldWide}>
          <label htmlFor="verification-note" className={styles.label}>
            บันทึกเพิ่มเติม (ไม่บังคับ)
          </label>
          <textarea
            id="verification-note"
            className={styles.textarea}
            value={note}
            onChange={(event) => setNote(event.target.value)}
            disabled={isBusy}
            maxLength={VERIFICATION_NOTE_MAX_LENGTH}
            rows={3}
          />
        </div>
      </div>

      {validationError && (
        <div className={styles.formError} role="alert">
          {validationError}
        </div>
      )}
      {submitError && (
        <div className={styles.formError} role="alert">
          {submitError}
        </div>
      )}

      <button type="submit" className={styles.submitButton} disabled={isBusy}>
        {isSubmitting ? "กำลังบันทึก…" : "ส่งผลการตรวจสอบ"}
      </button>
    </form>
  );
}
