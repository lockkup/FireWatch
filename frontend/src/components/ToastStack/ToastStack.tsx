import { useEffect } from "react";
import { Link } from "react-router-dom";

import { useAlertNotifications, type AlertToast } from "../../notifications/AlertNotificationContext";
import { SEVERITY_LABELS_TH } from "../../pages/Alerts/fireAlertPresentation";
import { IconClose } from "../icons/Icons";
import styles from "./ToastStack.module.css";

const TOAST_AUTO_DISMISS_MS = 8000;

/** In-app toast stack (Phase 4B section 9), mounted once at the
 * application root so toasts (and mark-seen retry feedback) survive
 * route navigation. Never uses the Browser Notification API and never
 * plays audio -- purely an in-page element. The setTimeout here is a
 * one-shot per-toast auto-dismiss timer, not network polling (see
 * src/notifications/alertPollingLoop.ts for the one place that is). */
export function ToastStack() {
  const { toasts, dismissToast, actionFeedback, dismissActionFeedback, markSeenThroughForClick } =
    useAlertNotifications();

  if (toasts.length === 0 && !actionFeedback) {
    return null;
  }

  return (
    <div className={styles.stack} aria-live="polite" role="status">
      {actionFeedback && (
        <div className={styles.feedbackToast}>
          <span className={styles.feedbackText}>ไม่สามารถทำเครื่องหมายว่าเห็นแล้วได้ กรุณาลองใหม่</span>
          <div className={styles.feedbackActions}>
            <button
              type="button"
              className={styles.retryButton}
              onClick={() => void markSeenThroughForClick(actionFeedback.alertId)}
            >
              ลองใหม่
            </button>
            <button
              type="button"
              className={styles.closeButton}
              onClick={dismissActionFeedback}
              aria-label="ปิด"
            >
              <IconClose className={styles.closeIcon} />
            </button>
          </div>
        </div>
      )}

      {toasts.map((toast) => (
        <AlertToastItem key={toast.alertId} toast={toast} onDismiss={() => dismissToast(toast.alertId)} />
      ))}
    </div>
  );
}

function AlertToastItem({ toast, onDismiss }: { toast: AlertToast; onDismiss: () => void }) {
  useEffect(() => {
    const timeoutId = setTimeout(onDismiss, TOAST_AUTO_DISMISS_MS);
    return () => clearTimeout(timeoutId);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [toast.alertId]);

  return (
    <div className={`${styles.toast} ${styles[toast.severity]}`}>
      <div className={styles.toastBody}>
        <strong>แจ้งเตือนใหม่ #{toast.alertId}</strong>
        <div className={styles.toastMeta}>
          {SEVERITY_LABELS_TH[toast.severity]} · คะแนนความเสี่ยง {toast.riskScore}
        </div>
        <Link to={`/alerts/${toast.alertId}`} className={styles.toastLink} onClick={onDismiss}>
          ดูรายละเอียด
        </Link>
      </div>
      <button type="button" className={styles.closeButton} onClick={onDismiss} aria-label="ปิดการแจ้งเตือน">
        <IconClose className={styles.closeIcon} />
      </button>
    </div>
  );
}
