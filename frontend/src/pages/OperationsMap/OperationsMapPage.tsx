import { useCallback, useEffect, useMemo, useState, type MouseEvent } from "react";
import { Link, useNavigate } from "react-router-dom";

import { ApiError } from "../../api/client";
import { getOperationalMap, type OperationalMap, type OperationalMapEvent } from "../../api/operationalMap";
import { AppSidebar } from "../../components/AppSidebar/AppSidebar";
import { IconMenu, IconRefresh } from "../../components/icons/Icons";
import { NotificationBell } from "../../components/NotificationBell/NotificationBell";
import { OperationsMapView } from "../../components/OperationsMap/OperationsMapView";
import {
  RISK_LEVEL_FILTER_OPTIONS,
  RISK_LEVEL_ORDER,
  riskLevelColor,
  riskLevelLabel,
} from "../../components/OperationsMap/operationsMapPresentation";
import { useAlertNotifications } from "../../notifications/AlertNotificationContext";
import { SEVERITY_LABELS_TH, STATUS_FILTER_OPTIONS, STATUS_LABELS_TH } from "../Alerts/fireAlertPresentation";
import { bangkokLocalInputToUtcIso, formatBangkok, isCreatedRangeValid } from "../../utils/dateTime";
import styles from "./OperationsMapPage.module.css";

interface FilterState {
  monitoringAreaId: string;
  riskLevel: string;
  alertStatus: string;
  alertOnly: boolean;
  detectedFromLocal: string;
  detectedToLocal: string;
}

const EMPTY_FILTERS: FilterState = {
  monitoringAreaId: "",
  riskLevel: "",
  alertStatus: "",
  alertOnly: false,
  detectedFromLocal: "",
  detectedToLocal: "",
};

function parsePositiveInt(value: string): number | undefined {
  if (value.trim() === "") {
    return undefined;
  }
  const parsed = Number(value);
  return Number.isInteger(parsed) && parsed > 0 ? parsed : undefined;
}

function safeStatusLabel(status: string): string {
  return (STATUS_LABELS_TH as Record<string, string>)[status] ?? status;
}

function safeSeverityLabel(severity: string): string {
  return (SEVERITY_LABELS_TH as Record<string, string>)[severity] ?? severity;
}

export function OperationsMapPage() {
  const navigate = useNavigate();
  const { invalidationVersion, markSeenThroughForClick } = useAlertNotifications();

  const [isSidebarOpen, setSidebarOpen] = useState(false);
  const [filters, setFilters] = useState<FilterState>(EMPTY_FILTERS);
  const [data, setData] = useState<OperationalMap | null>(null);
  const [isLoading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [reloadToken, setReloadToken] = useState(0);
  const [selectedEventId, setSelectedEventId] = useState<number | null>(null);

  const detectedFromIso = useMemo(
    () => bangkokLocalInputToUtcIso(filters.detectedFromLocal),
    [filters.detectedFromLocal],
  );
  const detectedToIso = useMemo(() => bangkokLocalInputToUtcIso(filters.detectedToLocal), [filters.detectedToLocal]);
  const rangeIsInvalid = !isCreatedRangeValid(detectedFromIso, detectedToIso);

  function updateFilters(patch: Partial<FilterState>) {
    setFilters((current) => ({ ...current, ...patch }));
  }

  function resetFilters() {
    setFilters(EMPTY_FILTERS);
  }

  const load = useCallback(
    (signal: AbortSignal) => {
      if (rangeIsInvalid) {
        setLoading(false);
        setError(null);
        setData(null);
        return;
      }
      setLoading(true);
      setError(null);
      getOperationalMap(
        {
          monitoring_area_id: parsePositiveInt(filters.monitoringAreaId),
          risk_level: filters.riskLevel || undefined,
          alert_status: filters.alertStatus || undefined,
          alert_only: filters.alertOnly || undefined,
          detected_from: detectedFromIso ?? undefined,
          detected_to: detectedToIso ?? undefined,
        },
        signal,
      )
        .then((result) => {
          setData(result);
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
    [filters, rangeIsInvalid, detectedFromIso, detectedToIso],
  );

  useEffect(() => {
    const controller = new AbortController();
    load(controller.signal);
    return () => controller.abort();
    // invalidationVersion (Phase 4B): bumped by the alert-notification
    // poller whenever it detects fire_alert data changed -- refreshes
    // this already-mounted map without a polling loop of its own.
  }, [load, reloadToken, invalidationVersion]);

  const events = data?.events ?? [];
  const areaById = useMemo(
    () => new Map((data?.monitoring_areas ?? []).map((area) => [area.monitoring_area_id, area])),
    [data],
  );
  const zoneById = useMemo(
    () => new Map((data?.monitoring_zones ?? []).map((zone) => [zone.zone_id, zone])),
    [data],
  );
  const selectedEvent = events.find((event) => event.risk_evaluation_id === selectedEventId) ?? null;

  async function handleViewAlert(mouseEvent: MouseEvent, alertId: number) {
    mouseEvent.preventDefault();
    await markSeenThroughForClick(alertId);
    navigate(`/alerts/${alertId}`);
  }

  return (
    <div className={styles.app}>
      <AppSidebar isOpen={isSidebarOpen} pilotAreaTh="อำเภอเฉลิมพระเกียรติ จังหวัดน่าน" />

      <div className={styles.main}>
        <div className={styles.topBar}>
          <button
            type="button"
            className={styles.mobileMenuButton}
            onClick={() => setSidebarOpen((open) => !open)}
            aria-label="เปิดเมนู"
          >
            <IconMenu className={styles.mobileMenuIcon} />
          </button>
          <div className={styles.topBarSpacer} />
          <NotificationBell />
        </div>

        <section className={styles.content}>
          <div className={styles.headerRow}>
            <h1 className={styles.title}>แผนที่เฝ้าระวังไฟป่า</h1>
            <button type="button" className={styles.refreshButton} onClick={() => setReloadToken((token) => token + 1)}>
              <IconRefresh className={styles.refreshIcon} />
              รีเฟรช
            </button>
          </div>

          <FiltersPanel filters={filters} onChange={updateFilters} onReset={resetFilters} rangeIsInvalid={rangeIsInvalid} />

          {isLoading && !data && (
            <div className={styles.stateBox} role="status" aria-live="polite">
              กำลังโหลดข้อมูลแผนที่…
            </div>
          )}

          {!isLoading && error && !data && (
            <div className={styles.stateBox} role="alert">
              <p>{error}</p>
              <button type="button" className={styles.retryButton} onClick={() => setReloadToken((token) => token + 1)}>
                ลองใหม่อีกครั้ง
              </button>
            </div>
          )}

          {data && (
            <>
              {error && (
                <div className={styles.staleNotice} role="alert">
                  {error} — แสดงข้อมูลล่าสุดที่มีอยู่
                </div>
              )}

              {data.truncated && (
                <div className={styles.truncatedNotice} role="status">
                  แสดงเฉพาะเหตุการณ์ {events.length} รายการล่าสุด ยังมีเหตุการณ์อื่นที่ไม่ได้แสดง กรุณาจำกัดตัวกรองให้แคบลง
                </div>
              )}

              {data.configuration_error_count > 0 && (
                <div className={styles.configErrorNotice} role="status">
                  พบจุดความร้อน {data.configuration_error_count} จุดที่มีปัญหาการตั้งค่าและไม่สามารถประเมินความเสี่ยงได้
                </div>
              )}

              <div className={styles.layout}>
                <div className={styles.mapColumn}>
                  <div className={styles.mapFrame} data-testid="map-frame">
                    <OperationsMapView
                      areas={data.monitoring_areas}
                      zones={data.monitoring_zones}
                      events={events}
                      selectedEventId={selectedEventId}
                      onSelectEvent={setSelectedEventId}
                    />
                  </div>
                  <Legend />
                </div>

                <div className={styles.sidePanel}>
                  <EventListPanel events={events} selectedEventId={selectedEventId} onSelect={setSelectedEventId} />
                  <EventDetailPanel
                    event={selectedEvent}
                    areaById={areaById}
                    zoneById={zoneById}
                    onViewAlert={handleViewAlert}
                  />
                </div>
              </div>
            </>
          )}
        </section>
      </div>
    </div>
  );
}

function FiltersPanel({
  filters,
  onChange,
  onReset,
  rangeIsInvalid,
}: {
  filters: FilterState;
  onChange: (patch: Partial<FilterState>) => void;
  onReset: () => void;
  rangeIsInvalid: boolean;
}) {
  return (
    <div className={styles.filtersPanel}>
      <div className={styles.filterField}>
        <label htmlFor="map-filter-area">พื้นที่เฝ้าระวัง (รหัส)</label>
        <input
          id="map-filter-area"
          type="number"
          min={1}
          value={filters.monitoringAreaId}
          onChange={(event) => onChange({ monitoringAreaId: event.target.value })}
        />
      </div>

      <div className={styles.filterField}>
        <label htmlFor="map-filter-risk">ระดับความเสี่ยง</label>
        <select
          id="map-filter-risk"
          value={filters.riskLevel}
          onChange={(event) => onChange({ riskLevel: event.target.value })}
        >
          {RISK_LEVEL_FILTER_OPTIONS.map((option) => (
            <option key={option.value} value={option.value}>
              {option.label}
            </option>
          ))}
        </select>
      </div>

      <div className={styles.filterField}>
        <label htmlFor="map-filter-status">สถานะการแจ้งเตือน</label>
        <select
          id="map-filter-status"
          value={filters.alertStatus}
          onChange={(event) => onChange({ alertStatus: event.target.value })}
        >
          {STATUS_FILTER_OPTIONS.map((option) => (
            <option key={option.value} value={option.value}>
              {option.label}
            </option>
          ))}
        </select>
      </div>

      <div className={styles.filterFieldCheckbox}>
        <label htmlFor="map-filter-alert-only">
          <input
            id="map-filter-alert-only"
            type="checkbox"
            checked={filters.alertOnly}
            onChange={(event) => onChange({ alertOnly: event.target.checked })}
          />
          แสดงเฉพาะจุดที่มีการแจ้งเตือน
        </label>
      </div>

      <div className={styles.filterField}>
        <label htmlFor="map-filter-from">ตรวจพบตั้งแต่</label>
        <input
          id="map-filter-from"
          type="datetime-local"
          value={filters.detectedFromLocal}
          onChange={(event) => onChange({ detectedFromLocal: event.target.value })}
        />
      </div>

      <div className={styles.filterField}>
        <label htmlFor="map-filter-to">ถึง</label>
        <input
          id="map-filter-to"
          type="datetime-local"
          value={filters.detectedToLocal}
          onChange={(event) => onChange({ detectedToLocal: event.target.value })}
        />
      </div>

      <button type="button" className={styles.resetButton} onClick={onReset}>
        ล้างตัวกรอง
      </button>

      {rangeIsInvalid && (
        <div className={styles.filterError} role="alert">
          ช่วงเวลาที่เลือกไม่ถูกต้อง: วันที่เริ่มต้นต้องไม่เกินวันที่สิ้นสุด
        </div>
      )}
    </div>
  );
}

function Legend() {
  return (
    <div className={styles.legend} aria-label="คำอธิบายระดับความเสี่ยงบนแผนที่">
      <span className={styles.legendTitle}>ระดับความเสี่ยง</span>
      <ul className={styles.legendList}>
        {RISK_LEVEL_ORDER.map((level) => (
          <li key={level} className={styles.legendItem}>
            <span className={styles.legendSwatch} style={{ backgroundColor: riskLevelColor(level) }} aria-hidden="true" />
            {riskLevelLabel(level)}
          </li>
        ))}
      </ul>
    </div>
  );
}

function EventListPanel({
  events,
  selectedEventId,
  onSelect,
}: {
  events: OperationalMapEvent[];
  selectedEventId: number | null;
  onSelect: (riskEvaluationId: number) => void;
}) {
  return (
    <div className={styles.eventListPanel}>
      <h2 className={styles.sectionTitle}>รายการเหตุการณ์ ({events.length})</h2>
      {events.length === 0 ? (
        <p className={styles.emptyState}>ไม่พบเหตุการณ์ตามเงื่อนไขที่เลือก</p>
      ) : (
        <ul className={styles.eventList}>
          {events.map((event) => {
            const isSelected = selectedEventId === event.risk_evaluation_id;
            return (
              <li key={event.risk_evaluation_id}>
                <button
                  type="button"
                  aria-pressed={isSelected}
                  className={`${styles.eventListItem} ${isSelected ? styles.selected : ""}`}
                  onClick={() => onSelect(event.risk_evaluation_id)}
                >
                  <span
                    className={styles.eventListSwatch}
                    style={{ backgroundColor: riskLevelColor(event.risk_level) }}
                    aria-hidden="true"
                  />
                  <span className={styles.eventListRisk}>{riskLevelLabel(event.risk_level)}</span>
                  <span className={styles.eventListHotspot}>#{event.hotspot_id}</span>
                  <span className={styles.eventListTime}>{formatBangkok(event.detected_at_utc)}</span>
                  {event.alert_id !== null && <span className={styles.eventListAlertBadge}>แจ้งเตือน</span>}
                </button>
              </li>
            );
          })}
        </ul>
      )}
    </div>
  );
}

function EventDetailPanel({
  event,
  areaById,
  zoneById,
  onViewAlert,
}: {
  event: OperationalMapEvent | null;
  areaById: Map<number, { area_name: string }>;
  zoneById: Map<number, { zone_name: string }>;
  onViewAlert: (mouseEvent: MouseEvent, alertId: number) => void;
}) {
  if (event === null) {
    return (
      <div className={styles.detailPanel}>
        <h2 className={styles.sectionTitle}>รายละเอียดเหตุการณ์</h2>
        <p className={styles.emptyState}>เลือกเหตุการณ์บนแผนที่หรือในรายการเพื่อดูรายละเอียด</p>
      </div>
    );
  }

  const areaName = areaById.get(event.monitoring_area_id)?.area_name ?? `#${event.monitoring_area_id}`;
  const zoneName = zoneById.get(event.zone_id)?.zone_name ?? `#${event.zone_id}`;

  return (
    <div className={styles.detailPanel}>
      <h2 className={styles.sectionTitle}>รายละเอียดเหตุการณ์</h2>
      <dl className={styles.detailGrid}>
        <div className={styles.detailItem}>
          <dt>รหัสจุดความร้อน</dt>
          <dd>#{event.hotspot_id}</dd>
        </div>
        <div className={styles.detailItem}>
          <dt>ตรวจพบเมื่อ</dt>
          <dd>{formatBangkok(event.detected_at_utc)}</dd>
        </div>
        <div className={styles.detailItem}>
          <dt>คะแนนความเสี่ยง</dt>
          <dd>{event.final_score}</dd>
        </div>
        <div className={styles.detailItem}>
          <dt>ระดับความเสี่ยง</dt>
          <dd>{riskLevelLabel(event.risk_level)}</dd>
        </div>
        <div className={styles.detailItem}>
          <dt>พื้นที่เฝ้าระวัง</dt>
          <dd>{areaName}</dd>
        </div>
        <div className={styles.detailItem}>
          <dt>เขตพื้นที่</dt>
          <dd>{zoneName}</dd>
        </div>
      </dl>

      {event.alert_id !== null && (
        <div className={styles.alertBox} role="status">
          <p>
            สถานะการแจ้งเตือน: {event.alert_status ? safeStatusLabel(event.alert_status) : "-"}
          </p>
          <p>
            ความรุนแรง: {event.alert_severity ? safeSeverityLabel(event.alert_severity) : "-"}
          </p>
          <Link
            to={`/alerts/${event.alert_id}`}
            className={styles.alertLink}
            onClick={(mouseEvent) => onViewAlert(mouseEvent, event.alert_id as number)}
          >
            ดูรายละเอียดการแจ้งเตือน
          </Link>
        </div>
      )}
    </div>
  );
}
