import { useCallback, useEffect, useState } from "react";
import { Link, useParams } from "react-router-dom";

import { ApiError } from "../../api/client";
import { deactivateMonitoringArea, getMonitoringArea, type MonitoringArea } from "../../api/monitoringAreas";
import {
  listMonitoringZones,
  type MonitoringZone,
} from "../../api/monitoringZones";
import { useAuth } from "../../auth/AuthContext";
import { ConfirmDialog } from "../../components/ConfirmDialog/ConfirmDialog";
import { IconPlus } from "../../components/icons/Icons";
import { formatBangkok } from "../../utils/dateTime";
import { canAccessMonitoring, GEOMETRY_TYPE_LABELS_TH } from "./monitoringPresentation";
import styles from "./MonitoringAreaDetailPage.module.css";

type ZoneActiveFilter = "all" | "active" | "inactive";

function safeErrorMessage(caught: unknown): string {
  if (caught instanceof ApiError) {
    if (caught.status === 403) {
      return "คุณไม่มีสิทธิ์ดำเนินการนี้";
    }
    if (caught.status === 404) {
      return "ไม่พบพื้นที่เฝ้าระวังนี้";
    }
    return caught.message;
  }
  return "เกิดข้อผิดพลาด กรุณาลองใหม่อีกครั้ง";
}

export function MonitoringAreaDetailPage() {
  const { areaId } = useParams<{ areaId: string }>();
  const { user, status } = useAuth();
  const numericAreaId = Number(areaId);
  const isCheckingAuth = status === "loading";
  const canManage = user !== null && canAccessMonitoring(user.role);

  const [area, setArea] = useState<MonitoringArea | null>(null);
  const [isLoading, setLoading] = useState(true);
  const [loadError, setLoadError] = useState<{ status: number; message: string } | null>(null);

  const [zoneFilter, setZoneFilter] = useState<ZoneActiveFilter>("all");
  const [zones, setZones] = useState<MonitoringZone[] | null>(null);
  const [zonesLoading, setZonesLoading] = useState(true);
  const [zonesError, setZonesError] = useState<string | null>(null);

  const [isConfirmingDeactivate, setConfirmingDeactivate] = useState(false);
  const [isDeactivating, setDeactivating] = useState(false);
  const [deactivateError, setDeactivateError] = useState<string | null>(null);

  const load = useCallback(
    (signal?: AbortSignal) => {
      if (!Number.isInteger(numericAreaId) || numericAreaId <= 0) {
        setLoadError({ status: 404, message: "ไม่พบพื้นที่เฝ้าระวังนี้" });
        setLoading(false);
        return;
      }
      setLoading(true);
      setLoadError(null);
      getMonitoringArea(numericAreaId, signal)
        .then((result) => {
          setArea(result);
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
    [numericAreaId],
  );

  const loadZones = useCallback(
    (signal?: AbortSignal) => {
      if (!Number.isInteger(numericAreaId) || numericAreaId <= 0) {
        return;
      }
      setZonesLoading(true);
      setZonesError(null);
      listMonitoringZones(
        {
          monitoring_area_id: numericAreaId,
          is_active: zoneFilter === "all" ? undefined : zoneFilter === "active",
          limit: 100,
        },
        signal,
      )
        .then((results) => {
          setZones(results);
          setZonesLoading(false);
        })
        .catch((caught: unknown) => {
          if (caught instanceof DOMException && caught.name === "AbortError") {
            return;
          }
          setZonesError(safeErrorMessage(caught));
          setZonesLoading(false);
        });
    },
    [numericAreaId, zoneFilter],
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

  useEffect(() => {
    if (isCheckingAuth) {
      return;
    }
    if (!canManage) {
      setZonesLoading(false);
      return;
    }
    const controller = new AbortController();
    loadZones(controller.signal);
    return () => controller.abort();
  }, [isCheckingAuth, canManage, loadZones]);

  async function handleConfirmDeactivate() {
    setDeactivating(true);
    setDeactivateError(null);
    try {
      await deactivateMonitoringArea(numericAreaId);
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

  if (!area) {
    return null;
  }

  return (
    <div className={styles.page}>
      <BackLink />

      <div className={styles.header}>
        <div>
          <h1 className={styles.title}>{area.area_name}</h1>
          <div className={styles.subtitle}>{area.area_code}</div>
        </div>
        <span className={`${styles.statusPill} ${area.is_active ? styles.active : styles.inactive}`}>
          {area.is_active ? "ใช้งานอยู่" : "ปิดใช้งานแล้ว"}
        </span>
      </div>

      {deactivateError && (
        <div className={styles.errorNotice} role="alert">
          {deactivateError}
        </div>
      )}

      <section className={styles.section}>
        <h2 className={styles.sectionTitle}>ข้อมูลพื้นที่</h2>
        <div className={styles.infoGrid}>
          <Info label="จังหวัด" value={area.province_name} />
          <Info label="อำเภอ" value={area.district_name} />
          <Info label="ระยะกันชน (เมตร)" value={String(area.buffer_meter)} />
          <Info label="สร้างเมื่อ" value={formatBangkok(area.created_at)} />
          <Info label="อัปเดตล่าสุด" value={formatBangkok(area.updated_at)} />
        </div>
      </section>

      <section className={styles.section}>
        <h2 className={styles.sectionTitle}>ขอบเขตพื้นที่ (Boundary)</h2>
        {area.boundary_geojson === null ? (
          <p className={styles.muted}>ยังไม่มีข้อมูลขอบเขตสำหรับพื้นที่นี้</p>
        ) : (
          <p className={styles.muted}>มีข้อมูลขอบเขตสำหรับพื้นที่นี้แล้ว</p>
        )}
        <Link to={`/monitoring-areas/${area.monitoring_area_id}/boundary/edit`} className={styles.secondaryButton}>
          {area.boundary_geojson === null ? "วาดขอบเขตพื้นที่" : "แก้ไขขอบเขตพื้นที่"}
        </Link>
      </section>

      <div className={styles.actions}>
        <Link to={`/monitoring-areas/${area.monitoring_area_id}/edit`} className={styles.secondaryButton}>
          แก้ไขพื้นที่
        </Link>
        {area.is_active && (
          <button
            type="button"
            className={styles.dangerButton}
            onClick={() => setConfirmingDeactivate(true)}
          >
            ปิดใช้งานพื้นที่นี้
          </button>
        )}
      </div>

      <section className={styles.section}>
        <div className={styles.zonesHeader}>
          <h2 className={styles.sectionTitle}>เขตพื้นที่ในพื้นที่เฝ้าระวังนี้</h2>
          <Link to={`/monitoring-areas/${area.monitoring_area_id}/zones/new`} className={styles.primaryButtonSmall}>
            <IconPlus className={styles.buttonIcon} />
            เพิ่มเขตพื้นที่
          </Link>
        </div>

        <div className={styles.zoneFilter}>
          <label htmlFor="zone-active-filter">สถานะเขตพื้นที่</label>
          <select
            id="zone-active-filter"
            value={zoneFilter}
            onChange={(event) => setZoneFilter(event.target.value as ZoneActiveFilter)}
          >
            <option value="all">ทั้งหมด</option>
            <option value="active">ใช้งานอยู่</option>
            <option value="inactive">ปิดใช้งานแล้ว</option>
          </select>
        </div>

        {zonesLoading && (
          <div className={styles.stateBox} role="status" aria-live="polite">
            กำลังโหลดเขตพื้นที่…
          </div>
        )}

        {!zonesLoading && zonesError && (
          <div className={styles.stateBox} role="alert">
            <p>{zonesError}</p>
            <button type="button" className={styles.retryButton} onClick={() => loadZones()}>
              ลองใหม่อีกครั้ง
            </button>
          </div>
        )}

        {!zonesLoading && !zonesError && zones && zones.length === 0 && (
          <div className={styles.stateBox}>ยังไม่มีเขตพื้นที่ในพื้นที่เฝ้าระวังนี้</div>
        )}

        {!zonesLoading && !zonesError && zones && zones.length > 0 && (
          <ul className={styles.zoneList}>
            {zones.map((zone) => (
              <li key={zone.zone_id} className={styles.zoneRow}>
                <Link to={`/monitoring-zones/${zone.zone_id}`} className={styles.zoneLink}>
                  <span className={styles.zoneName}>{zone.zone_name}</span>
                  <span className={styles.zoneMeta}>
                    {GEOMETRY_TYPE_LABELS_TH[zone.geometry_type as keyof typeof GEOMETRY_TYPE_LABELS_TH] ??
                      zone.geometry_type}
                  </span>
                  <span
                    className={`${styles.statusPillSmall} ${zone.is_active ? styles.active : styles.inactive}`}
                  >
                    {zone.is_active ? "ใช้งานอยู่" : "ปิดใช้งานแล้ว"}
                  </span>
                </Link>
              </li>
            ))}
          </ul>
        )}
      </section>

      <ConfirmDialog
        isOpen={isConfirmingDeactivate}
        title="ยืนยันการปิดใช้งานพื้นที่"
        message={`ยืนยันว่าต้องการปิดใช้งานพื้นที่เฝ้าระวัง "${area.area_name}" ใช่หรือไม่ การดำเนินการนี้ไม่ใช่การลบข้อมูล สามารถแก้ไขให้กลับมาใช้งานได้ภายหลัง`}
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

function BackLink() {
  return (
    <Link to="/monitoring-areas" className={styles.backLink}>
      ← กลับไปยังรายการพื้นที่เฝ้าระวัง
    </Link>
  );
}
