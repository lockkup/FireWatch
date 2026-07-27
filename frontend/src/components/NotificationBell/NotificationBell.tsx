import { useEffect, useRef, useState } from "react";
import { Link, useNavigate } from "react-router-dom";

import { ApiError } from "../../api/client";
import { listFireAlerts, type FireAlert } from "../../api/fireAlerts";
import { useAlertNotifications } from "../../notifications/AlertNotificationContext";
import { STATUS_LABELS_TH, SEVERITY_LABELS_TH } from "../../pages/Alerts/fireAlertPresentation";
import { formatBangkok } from "../../utils/dateTime";
import { IconBell } from "../icons/Icons";
import styles from "./NotificationBell.module.css";

const DROPDOWN_FETCH_LIMIT = 10;

/** Notification bell + badge + dropdown (Phase 4B section 8), mounted
 * once in each authenticated header (TopHeader for Dashboard,
 * AlertsLayout's top bar for /alerts). Reads live state from
 * AlertNotificationContext -- never runs its own poll loop. */
export function NotificationBell() {
  const { summary, markAllSeen, markSeenThroughForClick } = useAlertNotifications();
  const navigate = useNavigate();

  const [isOpen, setOpen] = useState(false);
  const [alerts, setAlerts] = useState<FireAlert[] | null>(null);
  const [isLoading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const containerRef = useRef<HTMLDivElement>(null);
  const buttonRef = useRef<HTMLButtonElement>(null);

  const unseenCount = summary?.unseen_count ?? 0;
  const hasOpenCritical = (summary?.critical_open_count ?? 0) > 0;
  const badgeText = unseenCount > 99 ? "99+" : String(unseenCount);
  const lastSeenAlertId = summary?.last_seen_alert_id ?? 0;

  useEffect(() => {
    if (!isOpen) {
      return;
    }
    let cancelled = false;
    setLoading(true);
    setError(null);
    listFireAlerts({ limit: DROPDOWN_FETCH_LIMIT })
      .then((results) => {
        if (cancelled) return;
        setAlerts(results);
        setLoading(false);
      })
      .catch((caught: unknown) => {
        if (cancelled) return;
        setError(caught instanceof ApiError ? caught.message : "เกิดข้อผิดพลาด กรุณาลองใหม่อีกครั้ง");
        setLoading(false);
      });
    return () => {
      cancelled = true;
    };
  }, [isOpen]);

  useEffect(() => {
    if (!isOpen) {
      return;
    }

    function handleOutsideClick(event: MouseEvent) {
      if (containerRef.current && !containerRef.current.contains(event.target as Node)) {
        setOpen(false);
      }
    }

    function handleKeyDown(event: KeyboardEvent) {
      if (event.key === "Escape") {
        setOpen(false);
        buttonRef.current?.focus();
      }
    }

    document.addEventListener("mousedown", handleOutsideClick);
    document.addEventListener("keydown", handleKeyDown);
    return () => {
      document.removeEventListener("mousedown", handleOutsideClick);
      document.removeEventListener("keydown", handleKeyDown);
    };
  }, [isOpen]);

  const activeUnseenAlerts = (alerts ?? []).filter(
    (alert) =>
      (alert.alert_status === "open" || alert.alert_status === "acknowledged") &&
      alert.alert_id > lastSeenAlertId,
  );

  async function handleItemClick(alertId: number) {
    setOpen(false);
    await markSeenThroughForClick(alertId);
    navigate(`/alerts/${alertId}`);
  }

  return (
    <div className={styles.container} ref={containerRef}>
      <button
        ref={buttonRef}
        type="button"
        className={styles.bellButton}
        onClick={() => setOpen((open) => !open)}
        aria-haspopup="true"
        aria-expanded={isOpen}
        aria-label={
          unseenCount > 0
            ? `การแจ้งเตือน ${unseenCount} รายการที่ยังไม่ได้อ่าน`
            : "การแจ้งเตือน ไม่มีรายการใหม่"
        }
      >
        <IconBell className={styles.bellIcon} />
        {unseenCount > 0 && (
          <span className={styles.badge} aria-hidden="true">
            {badgeText}
          </span>
        )}
        {hasOpenCritical && <span className={styles.criticalDot} aria-hidden="true" />}
      </button>
      {hasOpenCritical && <span className={styles.srOnly}>มีการแจ้งเตือนวิกฤตที่ยังไม่ได้รับทราบ</span>}

      {isOpen && (
        <div className={styles.dropdown} role="menu" aria-label="รายการแจ้งเตือน">
          <div className={styles.dropdownHeader}>
            <span className={styles.dropdownTitle}>การแจ้งเตือน</span>
            <button type="button" className={styles.markAllButton} onClick={() => void markAllSeen()}>
              ทำเครื่องหมายว่าเห็นแล้วทั้งหมด
            </button>
          </div>

          {isLoading && (
            <div className={styles.stateBox} role="status" aria-live="polite">
              กำลังโหลด…
            </div>
          )}
          {!isLoading && error && (
            <div className={styles.stateBox} role="alert">
              {error}
            </div>
          )}
          {!isLoading && !error && activeUnseenAlerts.length === 0 && (
            <div className={styles.stateBox}>ไม่มีการแจ้งเตือนใหม่</div>
          )}
          {!isLoading && !error && activeUnseenAlerts.length > 0 && (
            <ul className={styles.list}>
              {activeUnseenAlerts.map((alert) => (
                <li key={alert.alert_id}>
                  <button
                    type="button"
                    role="menuitem"
                    className={styles.item}
                    onClick={() => void handleItemClick(alert.alert_id)}
                  >
                    <div className={styles.itemTop}>
                      <span className={`${styles.severityTag} ${styles[alert.severity]}`}>
                        {SEVERITY_LABELS_TH[alert.severity]}
                      </span>
                      <span className={`${styles.statusTag} ${styles[alert.alert_status]}`}>
                        {STATUS_LABELS_TH[alert.alert_status]}
                      </span>
                      <span className={styles.itemScore}>{alert.risk_score}</span>
                    </div>
                    <div className={styles.itemMeta}>
                      {alert.monitoring_area_id ? `พื้นที่ #${alert.monitoring_area_id}` : "-"} ·{" "}
                      {alert.zone_id ? `เขต #${alert.zone_id}` : "-"} · {formatBangkok(alert.created_at)}
                    </div>
                  </button>
                </li>
              ))}
            </ul>
          )}

          <Link to="/alerts" className={styles.viewAllLink} onClick={() => setOpen(false)}>
            ดูทั้งหมด
          </Link>
        </div>
      )}
    </div>
  );
}
