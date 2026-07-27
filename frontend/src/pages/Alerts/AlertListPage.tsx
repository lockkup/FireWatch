import { useCallback, useEffect, useMemo, useState, type MouseEvent } from "react";
import { Link, useNavigate } from "react-router-dom";

import { ApiError } from "../../api/client";
import { listFireAlerts, type FireAlert, type FireAlertSeverity, type FireAlertStatus } from "../../api/fireAlerts";
import { IconRefresh } from "../../components/icons/Icons";
import { useAlertNotifications } from "../../notifications/AlertNotificationContext";
import { bangkokLocalInputToUtcIso, formatBangkok, isCreatedRangeValid } from "../../utils/dateTime";
import styles from "./AlertListPage.module.css";
import { SEVERITY_FILTER_OPTIONS, SEVERITY_LABELS_TH, STATUS_FILTER_OPTIONS, STATUS_LABELS_TH } from "./fireAlertPresentation";

const PAGE_SIZE = 20;

interface FilterState {
  severity: FireAlertSeverity | "";
  alertStatus: FireAlertStatus | "";
  monitoringAreaId: string;
  zoneId: string;
  hotspotId: string;
  createdFromLocal: string;
  createdToLocal: string;
}

const EMPTY_FILTERS: FilterState = {
  severity: "",
  alertStatus: "",
  monitoringAreaId: "",
  zoneId: "",
  hotspotId: "",
  createdFromLocal: "",
  createdToLocal: "",
};

function parsePositiveInt(value: string): number | undefined {
  if (value.trim() === "") {
    return undefined;
  }
  const parsed = Number(value);
  return Number.isInteger(parsed) && parsed > 0 ? parsed : undefined;
}

export function AlertListPage() {
  const navigate = useNavigate();
  const { invalidationVersion, markSeenThroughForClick } = useAlertNotifications();
  const [filters, setFilters] = useState<FilterState>(EMPTY_FILTERS);
  const [skip, setSkip] = useState(0);
  const [alerts, setAlerts] = useState<FireAlert[] | null>(null);
  const [isLoading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [reloadToken, setReloadToken] = useState(0);

  async function handleViewDetails(event: MouseEvent, alertId: number) {
    event.preventDefault();
    await markSeenThroughForClick(alertId);
    navigate(`/alerts/${alertId}`);
  }

  const createdFromIso = useMemo(
    () => bangkokLocalInputToUtcIso(filters.createdFromLocal),
    [filters.createdFromLocal],
  );
  const createdToIso = useMemo(() => bangkokLocalInputToUtcIso(filters.createdToLocal), [filters.createdToLocal]);
  const rangeIsInvalid = !isCreatedRangeValid(createdFromIso, createdToIso);

  function updateFilters(patch: Partial<FilterState>) {
    setFilters((current) => ({ ...current, ...patch }));
    setSkip(0);
  }

  const load = useCallback(
    (signal: AbortSignal) => {
      if (rangeIsInvalid) {
        setLoading(false);
        setError(null);
        setAlerts(null);
        return;
      }

      setLoading(true);
      setError(null);

      listFireAlerts(
        {
          severity: filters.severity || undefined,
          alert_status: filters.alertStatus || undefined,
          monitoring_area_id: parsePositiveInt(filters.monitoringAreaId),
          zone_id: parsePositiveInt(filters.zoneId),
          hotspot_id: parsePositiveInt(filters.hotspotId),
          created_from: createdFromIso ?? undefined,
          created_to: createdToIso ?? undefined,
          skip,
          limit: PAGE_SIZE,
        },
        signal,
      )
        .then((results) => {
          setAlerts(results);
          setLoading(false);
        })
        .catch((caught: unknown) => {
          if (caught instanceof DOMException && caught.name === "AbortError") {
            return;
          }
          setError(caught instanceof ApiError ? caught.message : "เกิดข้อผิดพลาด กรุณาลองใหม่อีกครั้ง");
          setLoading(false);
        });
    },
    [
      filters.severity,
      filters.alertStatus,
      filters.monitoringAreaId,
      filters.zoneId,
      filters.hotspotId,
      createdFromIso,
      createdToIso,
      rangeIsInvalid,
      skip,
    ],
  );

  useEffect(() => {
    const controller = new AbortController();
    load(controller.signal);
    return () => controller.abort();
    // invalidationVersion (Phase 4B): bumped by the alert-notification
    // poller whenever it detects fire_alert data changed -- refetches
    // this already-mounted page without any polling loop of its own.
  }, [load, reloadToken, invalidationVersion]);

  const hasNextPage = (alerts?.length ?? 0) === PAGE_SIZE;
  const hasPrevPage = skip > 0;

  return (
    <div className={styles.page}>
      <div className={styles.headerRow}>
        <h1 className={styles.title}>ศูนย์แจ้งเตือนไฟป่า</h1>
        <button
          type="button"
          className={styles.refreshButton}
          onClick={() => setReloadToken((token) => token + 1)}
        >
          <IconRefresh className={styles.refreshIcon} />
          รีเฟรช
        </button>
      </div>

      <form className={styles.filters} aria-label="ตัวกรองการแจ้งเตือน">
        <div className={styles.field}>
          <label htmlFor="filter-severity">ระดับความรุนแรง</label>
          <select
            id="filter-severity"
            value={filters.severity}
            onChange={(event) => updateFilters({ severity: event.target.value as FireAlertSeverity | "" })}
          >
            {SEVERITY_FILTER_OPTIONS.map((option) => (
              <option key={option.value || "all"} value={option.value}>
                {option.label}
              </option>
            ))}
          </select>
        </div>

        <div className={styles.field}>
          <label htmlFor="filter-status">สถานะ</label>
          <select
            id="filter-status"
            value={filters.alertStatus}
            onChange={(event) => updateFilters({ alertStatus: event.target.value as FireAlertStatus | "" })}
          >
            {STATUS_FILTER_OPTIONS.map((option) => (
              <option key={option.value || "all"} value={option.value}>
                {option.label}
              </option>
            ))}
          </select>
        </div>

        <div className={styles.field}>
          <label htmlFor="filter-area">รหัสพื้นที่เฝ้าระวัง</label>
          <input
            id="filter-area"
            type="number"
            min={1}
            inputMode="numeric"
            value={filters.monitoringAreaId}
            onChange={(event) => updateFilters({ monitoringAreaId: event.target.value })}
            placeholder="ทั้งหมด"
          />
        </div>

        <div className={styles.field}>
          <label htmlFor="filter-zone">รหัสเขตพื้นที่</label>
          <input
            id="filter-zone"
            type="number"
            min={1}
            inputMode="numeric"
            value={filters.zoneId}
            onChange={(event) => updateFilters({ zoneId: event.target.value })}
            placeholder="ทั้งหมด"
          />
        </div>

        <div className={styles.field}>
          <label htmlFor="filter-hotspot">รหัสจุดความร้อน</label>
          <input
            id="filter-hotspot"
            type="number"
            min={1}
            inputMode="numeric"
            value={filters.hotspotId}
            onChange={(event) => updateFilters({ hotspotId: event.target.value })}
            placeholder="ทั้งหมด"
          />
        </div>

        <div className={styles.field}>
          <label htmlFor="filter-created-from">ตั้งแต่วันที่ (เวลาไทย)</label>
          <input
            id="filter-created-from"
            type="datetime-local"
            value={filters.createdFromLocal}
            onChange={(event) => updateFilters({ createdFromLocal: event.target.value })}
          />
        </div>

        <div className={styles.field}>
          <label htmlFor="filter-created-to">ถึงวันที่ (เวลาไทย)</label>
          <input
            id="filter-created-to"
            type="datetime-local"
            value={filters.createdToLocal}
            onChange={(event) => updateFilters({ createdToLocal: event.target.value })}
          />
        </div>
      </form>

      {rangeIsInvalid && (
        <div className={styles.validationError} role="alert">
          ช่วงเวลาสิ้นสุดต้องไม่เกิดก่อนช่วงเวลาเริ่มต้น
        </div>
      )}

      {isLoading && (
        <div className={styles.stateBox} role="status" aria-live="polite">
          กำลังโหลดข้อมูล…
        </div>
      )}

      {!isLoading && error && (
        <div className={styles.stateBox} role="alert">
          <p>{error}</p>
          <button type="button" className={styles.retryButton} onClick={() => setReloadToken((token) => token + 1)}>
            ลองใหม่อีกครั้ง
          </button>
        </div>
      )}

      {!isLoading && !error && !rangeIsInvalid && alerts && alerts.length === 0 && (
        <div className={styles.stateBox}>ไม่พบการแจ้งเตือนที่ตรงกับเงื่อนไข</div>
      )}

      {!isLoading && !error && alerts && alerts.length > 0 && (
        <>
          <div className={styles.tableWrap}>
            <table className={styles.table}>
              <thead>
                <tr>
                  <th>รหัสแจ้งเตือน</th>
                  <th>ระดับความรุนแรง</th>
                  <th>คะแนนความเสี่ยง</th>
                  <th>สถานะ</th>
                  <th>พื้นที่ / เขต</th>
                  <th>เวลาที่บันทึก</th>
                  <th>รายละเอียด</th>
                </tr>
              </thead>
              <tbody>
                {alerts.map((alert) => (
                  <AlertRow key={alert.alert_id} alert={alert} onViewDetails={handleViewDetails} />
                ))}
              </tbody>
            </table>
          </div>

          <ul className={styles.cardList}>
            {alerts.map((alert) => (
              <AlertCard key={alert.alert_id} alert={alert} onViewDetails={handleViewDetails} />
            ))}
          </ul>

          <div className={styles.pagination}>
            <button
              type="button"
              className={styles.pageButton}
              onClick={() => setSkip((current) => Math.max(0, current - PAGE_SIZE))}
              disabled={!hasPrevPage}
            >
              ก่อนหน้า
            </button>
            <button
              type="button"
              className={styles.pageButton}
              onClick={() => setSkip((current) => current + PAGE_SIZE)}
              disabled={!hasNextPage}
            >
              ถัดไป
            </button>
          </div>
        </>
      )}
    </div>
  );
}

interface AlertRowProps {
  alert: FireAlert;
  onViewDetails: (event: MouseEvent, alertId: number) => void;
}

function AlertRow({ alert, onViewDetails }: AlertRowProps) {
  return (
    <tr>
      <td>#{alert.alert_id}</td>
      <td>
        <SeverityPill severity={alert.severity} />
      </td>
      <td>{alert.risk_score}</td>
      <td>
        <StatusPill status={alert.alert_status} />
      </td>
      <td>
        <div>{alert.monitoring_area_id ? `พื้นที่ #${alert.monitoring_area_id}` : "-"}</div>
        <div className={styles.subtext}>{alert.zone_id ? `เขต #${alert.zone_id}` : "-"}</div>
      </td>
      <td>{formatBangkok(alert.created_at)}</td>
      <td>
        <Link
          className={styles.detailLink}
          to={`/alerts/${alert.alert_id}`}
          onClick={(event) => onViewDetails(event, alert.alert_id)}
        >
          ดูรายละเอียด
        </Link>
      </td>
    </tr>
  );
}

function AlertCard({ alert, onViewDetails }: AlertRowProps) {
  return (
    <li className={styles.card}>
      <div className={styles.cardHeader}>
        <span className={styles.cardId}>#{alert.alert_id}</span>
        <SeverityPill severity={alert.severity} />
      </div>
      <div className={styles.cardRow}>
        <span className={styles.cardLabel}>สถานะ</span>
        <StatusPill status={alert.alert_status} />
      </div>
      <div className={styles.cardRow}>
        <span className={styles.cardLabel}>คะแนนความเสี่ยง</span>
        <span>{alert.risk_score}</span>
      </div>
      <div className={styles.cardRow}>
        <span className={styles.cardLabel}>พื้นที่ / เขต</span>
        <span>
          {alert.monitoring_area_id ? `พื้นที่ #${alert.monitoring_area_id}` : "-"} ·{" "}
          {alert.zone_id ? `เขต #${alert.zone_id}` : "-"}
        </span>
      </div>
      <div className={styles.cardRow}>
        <span className={styles.cardLabel}>เวลาที่บันทึก</span>
        <span>{formatBangkok(alert.created_at)}</span>
      </div>
      <Link
        className={styles.cardDetailLink}
        to={`/alerts/${alert.alert_id}`}
        onClick={(event) => onViewDetails(event, alert.alert_id)}
      >
        ดูรายละเอียด
      </Link>
    </li>
  );
}

export function SeverityPill({ severity }: { severity: FireAlertSeverity }) {
  return (
    <span className={`${styles.severityPill} ${styles[severity]}`} aria-label={`ระดับความรุนแรง ${SEVERITY_LABELS_TH[severity]}`}>
      {SEVERITY_LABELS_TH[severity]}
    </span>
  );
}

export function StatusPill({ status }: { status: FireAlertStatus }) {
  return (
    <span className={`${styles.statusPill} ${styles[status]}`} aria-label={`สถานะ ${STATUS_LABELS_TH[status]}`}>
      {STATUS_LABELS_TH[status]}
    </span>
  );
}
