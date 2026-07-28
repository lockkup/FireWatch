import { useCallback, useEffect, useState } from "react";
import { Link, useParams } from "react-router-dom";

import {
  acknowledgeFireAlert,
  getFireAlert,
  resolveFireAlert,
  type FireAlertDetail,
} from "../../api/fireAlerts";
import { ApiError } from "../../api/client";
import { useAuth } from "../../auth/AuthContext";
import { AlertVerificationSection } from "../../components/AlertVerification/AlertVerificationSection";
import { ConfirmDialog } from "../../components/ConfirmDialog/ConfirmDialog";
import { useAlertNotifications } from "../../notifications/AlertNotificationContext";
import { formatBangkok } from "../../utils/dateTime";
import styles from "./AlertDetailPage.module.css";
import { SeverityPill, StatusPill } from "./AlertListPage";
import { canShowAcknowledge, canShowResolve } from "./fireAlertPresentation";
import { getReasonCodeLabel } from "./reasonCodeLabels";

type PendingAction = "acknowledge" | "resolve" | null;

function isValidCoordinate(latitude: number, longitude: number): boolean {
  return (
    Number.isFinite(latitude) &&
    Number.isFinite(longitude) &&
    latitude >= -90 &&
    latitude <= 90 &&
    longitude >= -180 &&
    longitude <= 180
  );
}

export function AlertDetailPage() {
  const { alertId } = useParams<{ alertId: string }>();
  const { user } = useAuth();
  const { invalidationVersion, refreshSummaryNow } = useAlertNotifications();
  const numericAlertId = Number(alertId);

  const [alert, setAlert] = useState<FireAlertDetail | null>(null);
  const [isLoading, setLoading] = useState(true);
  const [loadError, setLoadError] = useState<{ status: number; message: string } | null>(null);

  const [pendingAction, setPendingAction] = useState<PendingAction>(null);
  const [isSubmitting, setSubmitting] = useState(false);
  const [actionError, setActionError] = useState<string | null>(null);
  const [actionSuccessMessage, setActionSuccessMessage] = useState<string | null>(null);

  const load = useCallback(
    (signal?: AbortSignal) => {
      setLoading(true);
      setLoadError(null);
      getFireAlert(numericAlertId, signal)
        .then((detail) => {
          setAlert(detail);
          setLoading(false);
        })
        .catch((caught: unknown) => {
          if (caught instanceof DOMException && caught.name === "AbortError") {
            return;
          }
          if (caught instanceof ApiError) {
            setLoadError({ status: caught.status, message: caught.message });
          } else {
            setLoadError({ status: 0, message: "เกิดข้อผิดพลาด กรุณาลองใหม่อีกครั้ง" });
          }
          setLoading(false);
        });
    },
    [numericAlertId],
  );

  useEffect(() => {
    if (!Number.isInteger(numericAlertId) || numericAlertId <= 0) {
      setLoadError({ status: 404, message: "ไม่พบการแจ้งเตือนนี้" });
      setLoading(false);
      return;
    }
    const controller = new AbortController();
    load(controller.signal);
    return () => controller.abort();
    // invalidationVersion (Phase 4B): bumped by the alert-notification
    // poller whenever it detects fire_alert data changed -- refetches
    // this already-mounted page without any polling loop of its own.
  }, [load, numericAlertId, invalidationVersion]);

  async function runAction(action: Exclude<PendingAction, null>) {
    if (isSubmitting) {
      return;
    }
    setSubmitting(true);
    setActionError(null);
    try {
      const mutate = action === "acknowledge" ? acknowledgeFireAlert : resolveFireAlert;
      await mutate(numericAlertId);
      // Never invent the final status locally -- always re-read the
      // server-confirmed detail (also refreshes the context projection,
      // which the mutation response does not include).
      load();
      // Phase 4B: refresh the notification badge/dropdown immediately
      // rather than waiting for the next scheduled poll.
      refreshSummaryNow();
      setActionSuccessMessage(
        action === "acknowledge" ? "รับทราบการแจ้งเตือนเรียบร้อยแล้ว" : "ปิดเหตุการแจ้งเตือนเรียบร้อยแล้ว",
      );
    } catch (caught) {
      if (caught instanceof ApiError) {
        if (caught.status === 409) {
          setActionError("สถานะของการแจ้งเตือนนี้เปลี่ยนไปแล้ว ระบบได้โหลดข้อมูลล่าสุดให้แล้ว");
          load();
        } else if (caught.status === 403) {
          setActionError("คุณไม่มีสิทธิ์ดำเนินการนี้");
        } else if (caught.status === 404) {
          setActionError("ไม่พบการแจ้งเตือนนี้");
        } else if (caught.status === 422) {
          setActionError(caught.message);
        } else {
          setActionError("เกิดข้อผิดพลาด กรุณาลองใหม่อีกครั้ง");
        }
      } else {
        setActionError("เกิดข้อผิดพลาด กรุณาลองใหม่อีกครั้ง");
      }
    } finally {
      setSubmitting(false);
      setPendingAction(null);
    }
  }

  if (isLoading) {
    return (
      <div className={styles.page}>
        <BackLink />
        <div className={styles.stateBox} role="status" aria-live="polite">
          กำลังโหลดข้อมูล…
        </div>
      </div>
    );
  }

  if (loadError) {
    return (
      <div className={styles.page}>
        <BackLink />
        <div className={styles.stateBox} role="alert">
          <p>{loadError.status === 404 ? "ไม่พบการแจ้งเตือนนี้" : loadError.message}</p>
          {loadError.status !== 404 && (
            <button type="button" className={styles.retryButton} onClick={() => load()}>
              ลองใหม่อีกครั้ง
            </button>
          )}
        </div>
      </div>
    );
  }

  if (!alert || !user) {
    return null;
  }

  const showAcknowledge = canShowAcknowledge(user.role, alert.alert_status);
  const showResolve = canShowResolve(user.role, alert.alert_status);
  const context = alert.context;

  return (
    <div className={styles.page}>
      <BackLink />

      <div className={styles.header}>
        <div>
          <h1 className={styles.title}>การแจ้งเตือน #{alert.alert_id}</h1>
          <div className={styles.subtitle}>รหัสผลประเมินความเสี่ยง #{alert.risk_evaluation_id}</div>
        </div>
        <div className={styles.badges}>
          <SeverityPill severity={alert.severity} />
          <StatusPill status={alert.alert_status} />
        </div>
      </div>

      {actionSuccessMessage && (
        <div className={styles.successNotice} role="status">
          {actionSuccessMessage}
        </div>
      )}
      {actionError && (
        <div className={styles.errorNotice} role="alert">
          {actionError}
        </div>
      )}

      <section className={styles.section}>
        <h2 className={styles.sectionTitle}>ข้อมูลการแจ้งเตือน</h2>
        <div className={styles.infoGrid}>
          <Info label="คะแนนความเสี่ยง" value={String(alert.risk_score)} />
          <Info label="เวอร์ชันนโยบาย" value={alert.generation_policy_version} />
          <Info label="รหัสจุดความร้อน" value={`#${alert.hotspot_id}`} />
          <Info label="พื้นที่เฝ้าระวัง" value={context?.monitoring_area_name ?? (alert.monitoring_area_id ? `#${alert.monitoring_area_id}` : "-")} />
          <Info label="เขตพื้นที่" value={context?.zone_name ?? (alert.zone_id ? `#${alert.zone_id}` : "-")} />
          <Info label="เวลาที่สร้างการแจ้งเตือน" value={formatBangkok(alert.created_at)} />
          <Info label="เวลาที่อัปเดตล่าสุด" value={formatBangkok(alert.updated_at)} />
          {context && <Info label="เวลาที่ตรวจพบ" value={formatBangkok(context.detected_at_utc)} />}
        </div>
      </section>

      {context && (
        <section className={styles.section}>
          <h2 className={styles.sectionTitle}>ตำแหน่งที่ตรวจพบ</h2>
          {isValidCoordinate(context.latitude, context.longitude) ? (
            <div className={styles.locationBox}>
              <div>
                ละติจูด {context.latitude.toFixed(6)}, ลองจิจูด {context.longitude.toFixed(6)}
              </div>
              <a
                className={styles.mapLink}
                href={`https://www.google.com/maps?q=${context.latitude},${context.longitude}`}
                target="_blank"
                rel="noopener noreferrer"
              >
                เปิดใน Google Maps ↗
              </a>
            </div>
          ) : (
            <div className={styles.locationBox}>ไม่มีพิกัดที่ถูกต้อง</div>
          )}
        </section>
      )}

      {context && (
        <section className={styles.section}>
          <h2 className={styles.sectionTitle}>เหตุผลของผลประเมิน</h2>
          {context.reason_codes.length === 0 ? (
            <p className={styles.muted}>ไม่มีข้อมูลเหตุผล</p>
          ) : (
            <ul className={styles.reasonList}>
              {context.reason_codes.map((code) => (
                <li key={String(code)}>{getReasonCodeLabel(String(code))}</li>
              ))}
            </ul>
          )}
        </section>
      )}

      {context && context.contributions.length > 0 && (
        <section className={styles.section}>
          <h2 className={styles.sectionTitle}>องค์ประกอบคะแนน</h2>
          <pre className={styles.contributionsBox}>{JSON.stringify(context.contributions, null, 2)}</pre>
        </section>
      )}

      <section className={styles.section}>
        <h2 className={styles.sectionTitle}>ประวัติการดำเนินการ</h2>
        <div className={styles.infoGrid}>
          <Info
            label="รับทราบเมื่อ"
            value={alert.acknowledged_at ? formatBangkok(alert.acknowledged_at) : "ยังไม่รับทราบ"}
          />
          <Info label="รับทราบโดย (รหัสผู้ใช้)" value={alert.acknowledged_by ? `#${alert.acknowledged_by}` : "-"} />
          <Info label="ปิดเหตุเมื่อ" value={alert.resolved_at ? formatBangkok(alert.resolved_at) : "ยังไม่ปิดเหตุ"} />
          <Info label="ปิดเหตุโดย (รหัสผู้ใช้)" value={alert.resolved_by ? `#${alert.resolved_by}` : "-"} />
        </div>
      </section>

      <AlertVerificationSection alertId={alert.alert_id} role={user.role} />

      {(showAcknowledge || showResolve) && (
        <div className={styles.actions}>
          {showAcknowledge && (
            <button
              type="button"
              className={styles.acknowledgeButton}
              onClick={() => setPendingAction("acknowledge")}
              disabled={isSubmitting}
            >
              รับทราบการแจ้งเตือน
            </button>
          )}
          {showResolve && (
            <button
              type="button"
              className={styles.resolveButton}
              onClick={() => setPendingAction("resolve")}
              disabled={isSubmitting}
            >
              ปิดเหตุการแจ้งเตือน
            </button>
          )}
        </div>
      )}

      <ConfirmDialog
        isOpen={pendingAction !== null}
        title={pendingAction === "acknowledge" ? "ยืนยันการรับทราบ" : "ยืนยันการปิดเหตุ"}
        message={
          pendingAction === "acknowledge"
            ? `ยืนยันว่าต้องการรับทราบการแจ้งเตือน #${alert.alert_id} ใช่หรือไม่`
            : `ยืนยันว่าต้องการปิดเหตุการแจ้งเตือน #${alert.alert_id} ใช่หรือไม่`
        }
        confirmLabel={pendingAction === "acknowledge" ? "รับทราบ" : "ปิดเหตุ"}
        isSubmitting={isSubmitting}
        onConfirm={() => pendingAction && runAction(pendingAction)}
        onCancel={() => setPendingAction(null)}
      />
    </div>
  );
}

function Info({ label, value }: { label: string; value: string }) {
  return (
    <div className={styles.infoItem}>
      <div className={styles.infoLabel}>{label}</div>
      <div className={styles.infoValue}>{value}</div>
    </div>
  );
}

function BackLink() {
  return (
    <Link to="/alerts" className={styles.backLink}>
      ← กลับไปยังศูนย์แจ้งเตือนไฟป่า
    </Link>
  );
}
