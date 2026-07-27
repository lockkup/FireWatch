import { useCallback, useEffect, useState, type MouseEvent } from "react";
import { useNavigate } from "react-router-dom";

import { ApiError } from "../../api/client";
import { getOperationalDashboard, type OperationalDashboard, type WorkerStatusSummary } from "../../api/operationalDashboard";
import { AppSidebar } from "../../components/AppSidebar/AppSidebar";
import { IconRefresh } from "../../components/icons/Icons";
import { MonitoringZoneModal } from "../../components/MonitoringZoneModal/MonitoringZoneModal";
import { SummaryCard } from "../../components/SummaryCard/SummaryCard";
import { TopHeader } from "../../components/TopHeader/TopHeader";
import { mockPilotArea, type SavedZone } from "../../mocks/mockDashboardData";
import { useAlertNotifications } from "../../notifications/AlertNotificationContext";
import { SeverityPill, StatusPill } from "../../pages/Alerts/AlertListPage";
import { STATUS_LABELS_TH } from "../../pages/Alerts/fireAlertPresentation";
import { formatBangkok } from "../../utils/dateTime";
import styles from "./DashboardLayout.module.css";

const SEVERITY_BUCKET_LABELS_TH: Record<string, string> = {
  low: "ต่ำ",
  watch: "เฝ้าระวัง",
  medium: "ปานกลาง",
  high: "สูง",
  critical: "วิกฤต",
};

const SEVERITY_BUCKET_ORDER = ["low", "watch", "medium", "high", "critical"] as const;
const STATUS_BUCKET_ORDER = ["open", "acknowledged", "resolved"] as const;

const WORKER_STATUS_LABELS_TH: Record<string, string> = {
  never_run: "ยังไม่เคยทำงาน",
  success: "สำเร็จ",
  partial_failure: "สำเร็จบางส่วน",
  failed: "ล้มเหลว",
};

/** Real operational dashboard (Phase 4C) -- replaces the Phase 4A mock
 * hotspot/event/map workspace with the committed GET /api/operations/
 * dashboard response. The authenticated shell (AppSidebar, TopHeader,
 * the monitoring-zone creation modal, and this layout's own grid) is
 * otherwise unchanged from Phase 4A -- monitoring-zone creation remains
 * its own, separate, still-mock feature outside Phase 4C's scope. There
 * is exactly one data fetch effect here and no timer of any kind --
 * refreshing happens only on mount, on invalidationVersion changing
 * (Phase 4B's poller detected new fire_alert data), or the manual
 * refresh button in TopHeader. */
export function DashboardLayout() {
  const navigate = useNavigate();
  const { invalidationVersion, markSeenThroughForClick } = useAlertNotifications();

  const [isSidebarOpen, setSidebarOpen] = useState(false);
  const [isZoneModalOpen, setZoneModalOpen] = useState(false);
  const [zoneSavedMessage, setZoneSavedMessage] = useState<string | null>(null);

  const [dashboard, setDashboard] = useState<OperationalDashboard | null>(null);
  const [isLoading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [reloadToken, setReloadToken] = useState(0);
  const [lastUpdatedAt, setLastUpdatedAt] = useState<string | null>(null);

  const load = useCallback((signal: AbortSignal) => {
    setLoading(true);
    setError(null);
    getOperationalDashboard(signal)
      .then((result) => {
        setDashboard(result);
        setLoading(false);
        setLastUpdatedAt(result.generated_at_utc);
      })
      .catch((caught: unknown) => {
        if (caught instanceof DOMException && caught.name === "AbortError") {
          return;
        }
        setError(caught instanceof ApiError ? caught.message : "เกิดข้อผิดพลาด กรุณาลองใหม่อีกครั้ง");
        setLoading(false);
      });
  }, []);

  useEffect(() => {
    const controller = new AbortController();
    load(controller.signal);
    return () => controller.abort();
    // invalidationVersion (Phase 4B): bumped by the alert-notification
    // poller whenever it detects fire_alert data changed -- refreshes
    // this already-mounted dashboard without a polling loop of its own.
  }, [load, reloadToken, invalidationVersion]);

  async function handleViewAlert(event: MouseEvent, alertId: number) {
    event.preventDefault();
    await markSeenThroughForClick(alertId);
    navigate(`/alerts/${alertId}`);
  }

  function handleSaveZone(zone: SavedZone) {
    setZoneModalOpen(false);
    setZoneSavedMessage(`บันทึกเขต "${zone.name}" (${zone.type}) เรียบร้อยแล้ว — ข้อมูลสาธิต`);
  }

  return (
    <div className={styles.app}>
      <AppSidebar
        isOpen={isSidebarOpen}
        activeNavId="overview"
        onNavSelect={(id) => {
          if (id === "zones") {
            setZoneModalOpen(true);
          }
        }}
        pilotAreaTh={mockPilotArea.th}
      />

      <div className={styles.main}>
        <TopHeader
          onToggleSidebar={() => setSidebarOpen((open) => !open)}
          onRefresh={() => setReloadToken((token) => token + 1)}
          onOpenZoneModal={() => setZoneModalOpen(true)}
          pilotAreaTh={mockPilotArea.th}
          pilotAreaEn={mockPilotArea.en}
        />

        <section className={styles.content}>
          {zoneSavedMessage && <div className={styles.saveNotice}>{zoneSavedMessage}</div>}

          {isLoading && !dashboard && (
            <div className={styles.stateBox} role="status" aria-live="polite">
              กำลังโหลดข้อมูลแดชบอร์ด…
            </div>
          )}

          {!isLoading && error && !dashboard && (
            <div className={styles.stateBox} role="alert">
              <p>{error}</p>
              <button
                type="button"
                className={styles.retryButton}
                onClick={() => setReloadToken((token) => token + 1)}
              >
                ลองใหม่อีกครั้ง
              </button>
            </div>
          )}

          {dashboard && (
            <>
              <div className={styles.updatedRow}>
                <span>
                  อัปเดตล่าสุด: {lastUpdatedAt ? formatBangkok(lastUpdatedAt) : "-"}
                  {isLoading && " (กำลังรีเฟรช…)"}
                </span>
                <button
                  type="button"
                  className={styles.refreshButton}
                  onClick={() => setReloadToken((token) => token + 1)}
                >
                  <IconRefresh className={styles.refreshIcon} />
                  รีเฟรช
                </button>
              </div>

              {error && (
                <div className={styles.staleNotice} role="alert">
                  {error} — แสดงข้อมูลล่าสุดที่มีอยู่
                </div>
              )}

              <div className={styles.statsGrid}>
                <SummaryCard
                  label="เหตุการณ์ที่ยังดำเนินการอยู่"
                  value={String(dashboard.alert_summary.active_count)}
                  meta="เปิดอยู่ + รับทราบแล้ว"
                  icon={<IconRefresh />}
                  accent="blue"
                />
                <SummaryCard
                  label="ยังไม่รับทราบ"
                  value={String(dashboard.alert_summary.open_count)}
                  meta="สถานะเปิดอยู่"
                  icon={<IconRefresh />}
                  accent="red"
                />
                <SummaryCard
                  label="วิกฤตที่ยังไม่รับทราบ"
                  value={String(dashboard.alert_summary.critical_open_count)}
                  meta="ระดับวิกฤต + เปิดอยู่"
                  icon={<IconRefresh />}
                  accent="orange"
                />
                <SummaryCard
                  label="ยังไม่ได้อ่าน"
                  value={String(dashboard.alert_summary.unseen_count)}
                  meta="สำหรับบัญชีนี้"
                  icon={<IconRefresh />}
                  accent="green"
                />
              </div>

              <div className={styles.analyticsGrid}>
                <SeverityAnalyticsCard data={dashboard.active_alerts_by_severity} />
                <StatusAnalyticsCard data={dashboard.alerts_by_status} />
              </div>

              <RecentAlertsCard alerts={dashboard.recent_alerts} onViewAlert={handleViewAlert} />

              <WorkerStatusSection
                providers={dashboard.provider_sync_statuses}
                riskEvaluationWorker={dashboard.risk_evaluation_worker_status}
                alertGenerationWorker={dashboard.alert_generation_worker_status}
              />
            </>
          )}
        </section>
      </div>

      <MonitoringZoneModal isOpen={isZoneModalOpen} onClose={() => setZoneModalOpen(false)} onSave={handleSaveZone} />
    </div>
  );
}

function SeverityAnalyticsCard({ data }: { data: OperationalDashboard["active_alerts_by_severity"] }) {
  const total = SEVERITY_BUCKET_ORDER.reduce((sum, key) => sum + data[key], 0);
  return (
    <article className={styles.analyticsCard}>
      <h2 className={styles.analyticsTitle}>ระดับความรุนแรงของเหตุการณ์ที่ยังดำเนินการอยู่</h2>
      <ul className={styles.barList}>
        {SEVERITY_BUCKET_ORDER.map((key) => {
          const count = data[key];
          const widthPercent = total > 0 ? Math.round((count / total) * 100) : 0;
          return (
            <li key={key} className={styles.barRow}>
              <span className={styles.barLabel}>{SEVERITY_BUCKET_LABELS_TH[key]}</span>
              <span className={styles.barTrack}>
                <span
                  className={`${styles.barFill} ${styles[key]}`}
                  style={{ width: `${widthPercent}%` }}
                />
              </span>
              <span className={styles.barCount}>{count}</span>
            </li>
          );
        })}
      </ul>
    </article>
  );
}

function StatusAnalyticsCard({ data }: { data: OperationalDashboard["alerts_by_status"] }) {
  const total = STATUS_BUCKET_ORDER.reduce((sum, key) => sum + data[key], 0);
  return (
    <article className={styles.analyticsCard}>
      <h2 className={styles.analyticsTitle}>สถานะการแจ้งเตือนทั้งหมด</h2>
      <ul className={styles.barList}>
        {STATUS_BUCKET_ORDER.map((key) => {
          const count = data[key];
          const widthPercent = total > 0 ? Math.round((count / total) * 100) : 0;
          return (
            <li key={key} className={styles.barRow}>
              <span className={styles.barLabel}>{STATUS_LABELS_TH[key]}</span>
              <span className={styles.barTrack}>
                <span
                  className={`${styles.barFill} ${styles[key]}`}
                  style={{ width: `${widthPercent}%` }}
                />
              </span>
              <span className={styles.barCount}>{count}</span>
            </li>
          );
        })}
      </ul>
    </article>
  );
}

function RecentAlertsCard({
  alerts,
  onViewAlert,
}: {
  alerts: OperationalDashboard["recent_alerts"];
  onViewAlert: (event: MouseEvent, alertId: number) => void;
}) {
  return (
    <article className={styles.recentCard}>
      <div className={styles.recentHead}>
        <h2 className={styles.analyticsTitle}>การแจ้งเตือนล่าสุด</h2>
        <a href="/alerts" className={styles.viewAllLink}>
          ดูทั้งหมด
        </a>
      </div>
      {alerts.length === 0 ? (
        <p className={styles.emptyState}>ยังไม่มีการแจ้งเตือนล่าสุด</p>
      ) : (
        <ul className={styles.recentList}>
          {alerts.map((alert) => (
            <li key={alert.alert_id} className={styles.recentItem}>
              <a
                href={`/alerts/${alert.alert_id}`}
                className={styles.recentLink}
                onClick={(event) => onViewAlert(event, alert.alert_id)}
              >
                <span className={styles.recentId}>#{alert.alert_id}</span>
                <SeverityPill severity={alert.severity} />
                <StatusPill status={alert.alert_status} />
                <span className={styles.recentScore}>{alert.risk_score}</span>
                <span className={styles.recentTime}>{formatBangkok(alert.created_at)}</span>
              </a>
            </li>
          ))}
        </ul>
      )}
    </article>
  );
}

function WorkerStatusSection({
  providers,
  riskEvaluationWorker,
  alertGenerationWorker,
}: {
  providers: OperationalDashboard["provider_sync_statuses"];
  riskEvaluationWorker: WorkerStatusSummary | null;
  alertGenerationWorker: WorkerStatusSummary | null;
}) {
  return (
    <article className={styles.workerSection}>
      <h2 className={styles.analyticsTitle}>สถานะการทำงานของระบบ</h2>
      <div className={styles.workerGrid}>
        <div className={styles.workerCard}>
          <h3 className={styles.workerCardTitle}>ดาวเทียม NASA FIRMS</h3>
          {providers.length === 0 ? (
            <p className={styles.emptyState}>ยังไม่เริ่มทำงาน (not_initialized)</p>
          ) : (
            providers.map((provider) => (
              <WorkerFactRows
                key={provider.provider}
                name={provider.provider}
                isEnabled={provider.is_enabled}
                isRunning={provider.is_running}
                lastStatus={provider.last_status}
                consecutiveFailures={provider.consecutive_failures}
                lastAttemptAt={provider.last_attempt_at}
                lastSuccessAt={provider.last_success_at}
                needsAttention={provider.needs_attention}
              />
            ))
          )}
        </div>

        <div className={styles.workerCard}>
          <h3 className={styles.workerCardTitle}>ประเมินความเสี่ยง</h3>
          {riskEvaluationWorker === null ? (
            <p className={styles.emptyState}>ยังไม่เริ่มทำงาน (not_initialized)</p>
          ) : (
            <WorkerFactRows
              name={riskEvaluationWorker.worker_name}
              isEnabled={riskEvaluationWorker.is_enabled}
              isRunning={riskEvaluationWorker.is_running}
              lastStatus={riskEvaluationWorker.last_status}
              consecutiveFailures={riskEvaluationWorker.consecutive_failures}
              lastAttemptAt={riskEvaluationWorker.last_attempt_at}
              lastSuccessAt={riskEvaluationWorker.last_success_at}
              needsAttention={riskEvaluationWorker.needs_attention}
            />
          )}
        </div>

        <div className={styles.workerCard}>
          <h3 className={styles.workerCardTitle}>สร้างการแจ้งเตือน</h3>
          {alertGenerationWorker === null ? (
            <p className={styles.emptyState}>ยังไม่เริ่มทำงาน (not_initialized)</p>
          ) : (
            <WorkerFactRows
              name={alertGenerationWorker.worker_name}
              isEnabled={alertGenerationWorker.is_enabled}
              isRunning={alertGenerationWorker.is_running}
              lastStatus={alertGenerationWorker.last_status}
              consecutiveFailures={alertGenerationWorker.consecutive_failures}
              lastAttemptAt={alertGenerationWorker.last_attempt_at}
              lastSuccessAt={alertGenerationWorker.last_success_at}
              needsAttention={alertGenerationWorker.needs_attention}
            />
          )}
        </div>
      </div>
    </article>
  );
}

function WorkerFactRows({
  isEnabled,
  isRunning,
  lastStatus,
  consecutiveFailures,
  lastAttemptAt,
  lastSuccessAt,
  needsAttention,
}: {
  name: string;
  isEnabled: boolean;
  isRunning: boolean;
  lastStatus: string;
  consecutiveFailures: number;
  lastAttemptAt: string | null;
  lastSuccessAt: string | null;
  needsAttention: boolean;
}) {
  return (
    <div>
      <div className={styles.workerRow}>
        <span className={styles.workerRowLabel}>สถานะล่าสุด</span>
        <span>{WORKER_STATUS_LABELS_TH[lastStatus] ?? lastStatus}</span>
      </div>
      <div className={styles.workerRow}>
        <span className={styles.workerRowLabel}>เปิดใช้งาน</span>
        <span>{isEnabled ? "เปิดใช้งาน" : "ปิดใช้งาน"}</span>
      </div>
      <div className={styles.workerRow}>
        <span className={styles.workerRowLabel}>กำลังทำงานอยู่</span>
        <span>{isRunning ? "กำลังทำงาน" : "ไม่ได้ทำงาน"}</span>
      </div>
      <div className={styles.workerRow}>
        <span className={styles.workerRowLabel}>ล้มเหลวติดต่อกัน</span>
        <span>{consecutiveFailures} ครั้ง</span>
      </div>
      <div className={styles.workerRow}>
        <span className={styles.workerRowLabel}>พยายามล่าสุด</span>
        <span>{lastAttemptAt ? formatBangkok(lastAttemptAt) : "-"}</span>
      </div>
      <div className={styles.workerRow}>
        <span className={styles.workerRowLabel}>สำเร็จล่าสุด</span>
        <span>{lastSuccessAt ? formatBangkok(lastSuccessAt) : "-"}</span>
      </div>
      {needsAttention && (
        <div className={styles.attentionNotice} role="alert">
          ต้องตรวจสอบ: พบความล้มเหลวหรือสถานะผิดปกติ
        </div>
      )}
    </div>
  );
}
