import { useCallback, useEffect, useRef, useState } from "react";

import type { Role } from "../../api/auth";
import { ApiError } from "../../api/client";
import {
  approveFireAlertVerification,
  listFireAlertVerifications,
  rejectFireAlertVerification,
  submitFireAlertVerification,
  type FireAlertVerification,
  type SubmitFireAlertVerificationRequest,
} from "../../api/fireAlertVerifications";
import {
  VERIFICATION_OBSERVATION_METHOD_LABELS_TH,
  VERIFICATION_OUTCOME_LABELS_TH,
  VERIFICATION_REVIEW_STATUS_LABELS_TH,
  canReviewVerification,
  canSubmitNewVerification,
  canSubmitVerification,
  getVerificationTrainingLabelText,
} from "../../pages/Alerts/fireAlertPresentation";
import { formatBangkok } from "../../utils/dateTime";
import styles from "./AlertVerificationSection.module.css";
import { VerificationReviewDialog, type ReviewAction } from "./VerificationReviewDialog";
import { VerificationSubmitForm } from "./VerificationSubmitForm";

interface AlertVerificationSectionProps {
  alertId: number;
  role: Role;
}

interface ReviewTarget {
  verification: FireAlertVerification;
  action: ReviewAction;
}

const GENERIC_ERROR_TH = "เกิดข้อผิดพลาด กรุณาลองใหม่อีกครั้ง";

function mutationErrorMessage(caught: unknown): string {
  if (caught instanceof ApiError) {
    if (caught.status === 403) {
      return "คุณไม่มีสิทธิ์ดำเนินการนี้";
    }
    if (caught.status === 404) {
      return "ไม่พบรายการตรวจสอบนี้";
    }
    if (caught.status === 422) {
      return caught.message;
    }
    return GENERIC_ERROR_TH;
  }
  return GENERIC_ERROR_TH;
}

/** Phase 4F2: the Fire Alert Verification workflow, added to the
 * existing alert-detail page as a clearly separated section -- entirely
 * independent from acknowledge/resolve (Phase 3D) and from risk
 * scoring. Loads verification history once per alertId, and refreshes
 * only after a successful submit/approve/reject or a manual retry --
 * never on a timer (see frontend/src/scopeGuards.test.ts). */
export function AlertVerificationSection({ alertId, role }: AlertVerificationSectionProps) {
  const [history, setHistory] = useState<FireAlertVerification[] | null>(null);
  const [loadError, setLoadError] = useState<{ status: number; message: string } | null>(null);
  const [isMutating, setMutating] = useState(false);
  const [mutationError, setMutationError] = useState<string | null>(null);
  const [successMessage, setSuccessMessage] = useState<string | null>(null);
  const [reviewTarget, setReviewTarget] = useState<ReviewTarget | null>(null);
  const [reviewError, setReviewError] = useState<string | null>(null);

  const requestSeqRef = useRef(0);
  const controllerRef = useRef<AbortController | null>(null);

  const load = useCallback(() => {
    controllerRef.current?.abort();
    const controller = new AbortController();
    controllerRef.current = controller;
    const requestId = ++requestSeqRef.current;

    setLoadError(null);
    listFireAlertVerifications(alertId, controller.signal)
      .then((data) => {
        if (requestSeqRef.current !== requestId) {
          return;
        }
        setHistory(data);
      })
      .catch((caught: unknown) => {
        if (requestSeqRef.current !== requestId) {
          return;
        }
        if (caught instanceof DOMException && caught.name === "AbortError") {
          return;
        }
        if (caught instanceof ApiError) {
          setLoadError({ status: caught.status, message: caught.message });
        } else {
          setLoadError({ status: 0, message: GENERIC_ERROR_TH });
        }
      });
  }, [alertId]);

  useEffect(() => {
    setHistory(null);
    setLoadError(null);
    setMutationError(null);
    setSuccessMessage(null);
    setReviewTarget(null);
    setReviewError(null);
    load();
    return () => controllerRef.current?.abort();
  }, [alertId, load]);

  async function handleSubmit(payload: SubmitFireAlertVerificationRequest): Promise<void> {
    if (isMutating) {
      return;
    }
    setMutating(true);
    setSuccessMessage(null);
    setMutationError(null);
    try {
      await submitFireAlertVerification(alertId, payload);
      setSuccessMessage("บันทึกผลการตรวจสอบเรียบร้อยแล้ว");
      load();
    } catch (caught) {
      if (caught instanceof ApiError && caught.status === 409) {
        // The refreshed history is about to make a new submission
        // disallowed, unmounting the form -- so the message must live on
        // the section itself (like the approve/reject 409 case below),
        // not as a form-local error that would disappear with it.
        setMutationError(
          "มีการตรวจสอบที่รอดำเนินการหรืออนุมัติแล้วอยู่สำหรับการแจ้งเตือนนี้ ระบบได้โหลดข้อมูลล่าสุดให้แล้ว",
        );
        load();
        return;
      }
      throw new Error(mutationErrorMessage(caught));
    } finally {
      setMutating(false);
    }
  }

  async function handleReviewConfirm(reviewNote: string | null) {
    if (!reviewTarget || isMutating) {
      return;
    }
    const { verification, action } = reviewTarget;
    setMutating(true);
    setReviewError(null);
    setSuccessMessage(null);
    try {
      if (action === "approve") {
        await approveFireAlertVerification(alertId, verification.verification_id, {
          review_note: reviewNote,
        });
        setSuccessMessage("อนุมัติผลการตรวจสอบเรียบร้อยแล้ว");
      } else {
        await rejectFireAlertVerification(alertId, verification.verification_id, {
          review_note: reviewNote ?? "",
        });
        setSuccessMessage("ปฏิเสธผลการตรวจสอบเรียบร้อยแล้ว");
      }
      setReviewTarget(null);
      load();
    } catch (caught) {
      if (caught instanceof ApiError && caught.status === 409) {
        setReviewTarget(null);
        setMutationError("รายการนี้ถูกตรวจสอบไปแล้ว ระบบได้โหลดข้อมูลล่าสุดให้แล้ว");
        load();
      } else {
        setReviewError(mutationErrorMessage(caught));
      }
    } finally {
      setMutating(false);
    }
  }

  if (loadError) {
    return (
      <section className={styles.section}>
        <h2 className={styles.sectionTitle}>การตรวจสอบภาคสนาม</h2>
        <div className={styles.stateBox} role="alert">
          <p>{loadError.message}</p>
          <button type="button" className={styles.retryButton} onClick={load}>
            ลองใหม่อีกครั้ง
          </button>
        </div>
      </section>
    );
  }

  if (history === null) {
    return (
      <section className={styles.section}>
        <h2 className={styles.sectionTitle}>การตรวจสอบภาคสนาม</h2>
        <div className={styles.stateBox} role="status" aria-live="polite">
          กำลังโหลดประวัติการตรวจสอบ…
        </div>
      </section>
    );
  }

  const verifications = history;
  const allowNewSubmission = canSubmitNewVerification(verifications);
  const activeVerification = verifications.find((entry) => entry.review_status !== "rejected") ?? null;

  return (
    <section className={styles.section}>
      <h2 className={styles.sectionTitle}>การตรวจสอบภาคสนาม</h2>

      <p className={styles.currentStateLine}>
        สถานะปัจจุบัน:{" "}
        {activeVerification
          ? VERIFICATION_REVIEW_STATUS_LABELS_TH[activeVerification.review_status]
          : "ยังไม่มีการตรวจสอบที่ใช้งานอยู่"}
      </p>

      {successMessage && (
        <div className={styles.successNotice} role="status">
          {successMessage}
        </div>
      )}
      {mutationError && (
        <div className={styles.errorNotice} role="alert">
          {mutationError}
        </div>
      )}

      {verifications.length === 0 ? (
        <p className={styles.muted}>ยังไม่มีประวัติการตรวจสอบสำหรับการแจ้งเตือนนี้</p>
      ) : (
        <ul className={styles.historyList}>
          {verifications.map((verification) => (
            <li key={verification.verification_id} className={styles.historyItem}>
              <div className={styles.historyHeader}>
                <span className={styles.historyOutcome}>
                  {VERIFICATION_OUTCOME_LABELS_TH[verification.outcome]}
                </span>
                <span className={styles.historyStatusBadge} data-status={verification.review_status}>
                  {VERIFICATION_REVIEW_STATUS_LABELS_TH[verification.review_status]}
                </span>
              </div>

              <div className={styles.historyGrid}>
                <HistoryField
                  label="วิธีตรวจสอบ"
                  value={VERIFICATION_OBSERVATION_METHOD_LABELS_TH[verification.observation_method]}
                />
                <HistoryField label="เวลาที่ตรวจพบ" value={formatBangkok(verification.observed_at_utc)} />
                <HistoryField label="เวลาที่ส่งรายงาน" value={formatBangkok(verification.submitted_at)} />
                <HistoryField
                  label="ข้อมูลสำหรับฝึก AI"
                  value={getVerificationTrainingLabelText(verification.training_label)}
                />
              </div>

              {verification.verification_note && (
                <p className={styles.historyNote}>
                  <strong>บันทึกจากผู้ตรวจสอบ:</strong> {verification.verification_note}
                </p>
              )}
              {verification.review_note && (
                <p className={styles.historyNote}>
                  <strong>บันทึกจากผู้ตรวจทาน:</strong> {verification.review_note}
                </p>
              )}

              {canReviewVerification(role) && verification.review_status === "pending_review" && (
                <div className={styles.reviewActions}>
                  <button
                    type="button"
                    className={styles.approveButton}
                    onClick={() => {
                      setReviewError(null);
                      setReviewTarget({ verification, action: "approve" });
                    }}
                    disabled={isMutating}
                  >
                    อนุมัติ
                  </button>
                  <button
                    type="button"
                    className={styles.rejectButton}
                    onClick={() => {
                      setReviewError(null);
                      setReviewTarget({ verification, action: "reject" });
                    }}
                    disabled={isMutating}
                  >
                    ปฏิเสธ
                  </button>
                </div>
              )}
            </li>
          ))}
        </ul>
      )}

      {canSubmitVerification(role) && !allowNewSubmission && (
        <p className={styles.muted}>
          ไม่สามารถส่งผลการตรวจสอบใหม่ได้ในขณะนี้ เนื่องจากมีรายการที่รอตรวจสอบหรืออนุมัติแล้วอยู่
        </p>
      )}

      {canSubmitVerification(role) && allowNewSubmission && (
        <VerificationSubmitForm disabled={isMutating} onSubmit={handleSubmit} />
      )}

      {reviewTarget && (
        <VerificationReviewDialog
          verification={reviewTarget.verification}
          action={reviewTarget.action}
          isSubmitting={isMutating}
          error={reviewError}
          onConfirm={handleReviewConfirm}
          onCancel={() => {
            setReviewTarget(null);
            setReviewError(null);
          }}
        />
      )}
    </section>
  );
}

function HistoryField({ label, value }: { label: string; value: string }) {
  return (
    <div className={styles.historyField}>
      <div className={styles.historyFieldLabel}>{label}</div>
      <div className={styles.historyFieldValue}>{value}</div>
    </div>
  );
}
