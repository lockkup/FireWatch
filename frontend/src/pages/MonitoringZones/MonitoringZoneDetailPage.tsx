import { useCallback, useEffect, useState } from "react";
import { Link, useParams } from "react-router-dom";

import { type AreaType, listAreaTypes } from "../../api/areaTypes";
import { ApiError } from "../../api/client";
import { deactivateMonitoringZone, getMonitoringZone, type MonitoringZone } from "../../api/monitoringZones";
import { useAuth } from "../../auth/AuthContext";
import { ConfirmDialog } from "../../components/ConfirmDialog/ConfirmDialog";
import { MonitoringGeometryPreview, type PreviewGeometry } from "../../components/MonitoringGeometryPreview/MonitoringGeometryPreview";
import { formatBangkok } from "../../utils/dateTime";
import { canAccessMonitoring, GEOMETRY_TYPE_LABELS_TH } from "../MonitoringAreas/monitoringPresentation";
import styles from "./MonitoringZoneDetailPage.module.css";

const AREA_TYPE_MISSING_MESSAGE = "ไม่พบข้อมูลประเภทพื้นที่";
const AREA_TYPE_LOAD_ERROR_MESSAGE = "ไม่สามารถโหลดข้อมูลประเภทพื้นที่ได้";

type AreaTypeLookupState =
  | { status: "loading" }
  | { status: "found"; areaType: AreaType }
  | { status: "missing" }
  | { status: "error" };

function areaTypeDisplayValue(state: AreaTypeLookupState, areaTypeId: number): string {
  if (state.status === "loading") {
    return "กำลังโหลดข้อมูลประเภทพื้นที่…";
  }
  if (state.status === "found") {
    const inactiveSuffix = state.areaType.is_active ? "" : " (ปิดใช้งานแล้ว)";
    return `${state.areaType.type_name} (${state.areaType.type_code})${inactiveSuffix}`;
  }
  if (state.status === "missing") {
    return `${AREA_TYPE_MISSING_MESSAGE} (#${areaTypeId})`;
  }
  return `${AREA_TYPE_LOAD_ERROR_MESSAGE} (#${areaTypeId})`;
}

function safeErrorMessage(caught: unknown): string {
  if (caught instanceof ApiError) {
    if (caught.status === 403) {
      return "คุณไม่มีสิทธิ์ดำเนินการนี้";
    }
    if (caught.status === 404) {
      return "ไม่พบเขตพื้นที่นี้";
    }
    return caught.message;
  }
  return "เกิดข้อผิดพลาด กรุณาลองใหม่อีกครั้ง";
}

function previewGeometryOf(zone: MonitoringZone): PreviewGeometry | null {
  if (zone.geometry_type === "circle") {
    if (zone.radius_meter === null) {
      return null;
    }
    return {
      kind: "circle",
      centerLatitude: zone.center_latitude,
      centerLongitude: zone.center_longitude,
      radiusMeter: zone.radius_meter,
    };
  }
  if (zone.geometry_type === "polygon" || zone.geometry_type === "line") {
    return { kind: zone.geometry_type, geojson: zone.geometry_geojson };
  }
  return null;
}

export function MonitoringZoneDetailPage() {
  const { zoneId } = useParams<{ zoneId: string }>();
  const { user, status } = useAuth();
  const numericZoneId = Number(zoneId);
  const isCheckingAuth = status === "loading";
  const canManage = user !== null && canAccessMonitoring(user.role);

  const [zone, setZone] = useState<MonitoringZone | null>(null);
  const [isLoading, setLoading] = useState(true);
  const [loadError, setLoadError] = useState<{ status: number; message: string } | null>(null);

  const [isConfirmingDeactivate, setConfirmingDeactivate] = useState(false);
  const [isDeactivating, setDeactivating] = useState(false);
  const [deactivateError, setDeactivateError] = useState<string | null>(null);

  const [areaTypeState, setAreaTypeState] = useState<AreaTypeLookupState>({ status: "loading" });

  const load = useCallback(
    (signal?: AbortSignal) => {
      if (!Number.isInteger(numericZoneId) || numericZoneId <= 0) {
        setLoadError({ status: 404, message: "ไม่พบเขตพื้นที่นี้" });
        setLoading(false);
        return;
      }
      setLoading(true);
      setLoadError(null);
      getMonitoringZone(numericZoneId, signal)
        .then((result) => {
          setZone(result);
          setLoading(false);
        })
        .catch((caught: unknown) => {
          if (caught instanceof DOMException && caught.name === "AbortError") {
            return;
          }
          if (caught instanceof ApiError) {
            setLoadError({ status: caught.status, message: safeErrorMessage(caught) });
          } else {
            setLoadError({ status: 0, message: "เกิดข้อผิดพลาด กรุณาลองใหม่อีกครั้ง" });
          }
          setLoading(false);
        });
    },
    [numericZoneId],
  );

  useEffect(() => {
    if (isCheckingAuth) {
      return;
    }
    if (!canManage) {
      setLoading(false);
      return;
    }
    const controller = new AbortController();
    load(controller.signal);
    return () => controller.abort();
  }, [isCheckingAuth, canManage, load]);

  const zoneAreaTypeId = zone?.area_type_id;

  useEffect(() => {
    if (isCheckingAuth || !canManage || zoneAreaTypeId === undefined) {
      return;
    }
    const controller = new AbortController();
    setAreaTypeState({ status: "loading" });
    // Mirrors MonitoringZoneFormPage's existing pattern: one bounded
    // GET /area-types call (no per-field or per-render requests), then
    // resolve the zone's area_type_id from the returned list.
    listAreaTypes({ limit: 100 }, controller.signal)
      .then((areaTypes) => {
        const match = areaTypes.find((candidate) => candidate.area_type_id === zoneAreaTypeId);
        setAreaTypeState(match ? { status: "found", areaType: match } : { status: "missing" });
      })
      .catch((caught: unknown) => {
        if (caught instanceof DOMException && caught.name === "AbortError") {
          return;
        }
        setAreaTypeState({ status: "error" });
      });
    return () => controller.abort();
  }, [isCheckingAuth, canManage, zoneAreaTypeId]);

  async function handleConfirmDeactivate() {
    setDeactivating(true);
    setDeactivateError(null);
    try {
      await deactivateMonitoringZone(numericZoneId);
      setConfirmingDeactivate(false);
      load();
    } catch (caught) {
      setDeactivateError(safeErrorMessage(caught));
    } finally {
      setDeactivating(false);
    }
  }

  if (isCheckingAuth) {
    return (
      <div className={styles.page}>
        <div className={styles.stateBox} role="status" aria-live="polite">
          กำลังตรวจสอบสิทธิ์การเข้าใช้งาน…
        </div>
      </div>
    );
  }

  if (!canManage) {
    return (
      <div className={styles.page}>
        <div className={styles.stateBox} role="alert">
          คุณไม่มีสิทธิ์เข้าถึงหน้านี้
        </div>
      </div>
    );
  }

  if (isLoading) {
    return (
      <div className={styles.page}>
        <BackLink zone={null} />
        <div className={styles.stateBox} role="status" aria-live="polite">
          กำลังโหลดข้อมูล…
        </div>
      </div>
    );
  }

  if (loadError) {
    return (
      <div className={styles.page}>
        <BackLink zone={null} />
        <div className={styles.stateBox} role="alert">
          <p>{loadError.message}</p>
          {loadError.status !== 404 && (
            <button type="button" className={styles.retryButton} onClick={() => load()}>
              ลองใหม่อีกครั้ง
            </button>
          )}
        </div>
      </div>
    );
  }

  if (!zone) {
    return null;
  }

  const geometryLabel =
    GEOMETRY_TYPE_LABELS_TH[zone.geometry_type as keyof typeof GEOMETRY_TYPE_LABELS_TH] ?? zone.geometry_type;

  return (
    <div className={styles.page}>
      <BackLink zone={zone} />

      <div className={styles.header}>
        <div>
          <h1 className={styles.title}>{zone.zone_name}</h1>
          <div className={styles.subtitle}>รหัสเขตพื้นที่ #{zone.zone_id}</div>
        </div>
        <span className={`${styles.statusPill} ${zone.is_active ? styles.active : styles.inactive}`}>
          {zone.is_active ? "ใช้งานอยู่" : "ปิดใช้งานแล้ว"}
        </span>
      </div>

      {deactivateError && (
        <div className={styles.errorNotice} role="alert">
          {deactivateError}
        </div>
      )}

      <div className={styles.layout}>
        <section className={styles.section}>
          <h2 className={styles.sectionTitle}>ข้อมูลเขตพื้นที่</h2>
          <div className={styles.infoGrid}>
            <Info label="พื้นที่เฝ้าระวัง" value={`#${zone.monitoring_area_id}`} />
            <Info label="ประเภทพื้นที่" value={areaTypeDisplayValue(areaTypeState, zone.area_type_id)} />
            <Info label="รูปแบบเขตพื้นที่" value={geometryLabel} />
            {zone.radius_meter !== null && <Info label="รัศมี (เมตร)" value={String(zone.radius_meter)} />}
            {zone.buffer_meter !== null && <Info label="ระยะกันชน (เมตร)" value={String(zone.buffer_meter)} />}
            <Info label="ค่าปรับคะแนนความเสี่ยง" value={String(zone.risk_score_adjustment)} />
            <Info label="ลำดับความสำคัญ" value={String(zone.priority)} />
            <Info label="คำแนะนำการแจ้งเตือน" value={zone.alert_action ?? "-"} />
            <Info label="สร้างเมื่อ" value={formatBangkok(zone.created_at)} />
            <Info label="อัปเดตล่าสุด" value={formatBangkok(zone.updated_at)} />
          </div>
        </section>

        <section className={styles.section}>
          <h2 className={styles.sectionTitle}>ตัวอย่างรูปทรง (ใช้อ้างอิงเท่านั้น)</h2>
          <MonitoringGeometryPreview geometry={previewGeometryOf(zone)} />
        </section>
      </div>

      <div className={styles.actions}>
        <Link to={`/monitoring-zones/${zone.zone_id}/edit`} className={styles.secondaryButton}>
          แก้ไขเขตพื้นที่
        </Link>
        {zone.is_active && (
          <button type="button" className={styles.dangerButton} onClick={() => setConfirmingDeactivate(true)}>
            ปิดใช้งานเขตพื้นที่นี้
          </button>
        )}
      </div>

      <ConfirmDialog
        isOpen={isConfirmingDeactivate}
        title="ยืนยันการปิดใช้งานเขตพื้นที่"
        message={`ยืนยันว่าต้องการปิดใช้งานเขตพื้นที่ "${zone.zone_name}" ใช่หรือไม่ การดำเนินการนี้ไม่ใช่การลบข้อมูล สามารถแก้ไขให้กลับมาใช้งานได้ภายหลัง`}
        confirmLabel="ปิดใช้งาน"
        isSubmitting={isDeactivating}
        onConfirm={() => void handleConfirmDeactivate()}
        onCancel={() => setConfirmingDeactivate(false)}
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

function BackLink({ zone }: { zone: MonitoringZone | null }) {
  const href = zone ? `/monitoring-areas/${zone.monitoring_area_id}` : "/monitoring-areas";
  return (
    <Link to={href} className={styles.backLink}>
      ← กลับไปยังพื้นที่เฝ้าระวัง
    </Link>
  );
}
