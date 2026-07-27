import { useCallback, useEffect, useState } from "react";
import { Link } from "react-router-dom";

import { ApiError } from "../../api/client";
import { listMonitoringAreas, type MonitoringArea } from "../../api/monitoringAreas";
import { useAuth } from "../../auth/AuthContext";
import { IconPlus, IconRefresh } from "../../components/icons/Icons";
import { canAccessMonitoring } from "./monitoringPresentation";
import styles from "./MonitoringAreaListPage.module.css";

const PAGE_SIZE = 20;

export function MonitoringAreaListPage() {
  const { user, status } = useAuth();
  // `status === "loading"` (the session check itself still in flight) is
  // distinct from "authenticated but this role is denied" -- ProtectedRoute
  // already prevents this page from mounting during "loading" in the real
  // app, but this page must not misreport a legitimate admin/operator as
  // unauthorized during that brief window regardless.
  const isCheckingAuth = status === "loading";
  const canManage = user !== null && canAccessMonitoring(user.role);

  const [skip, setSkip] = useState(0);
  const [areas, setAreas] = useState<MonitoringArea[] | null>(null);
  const [isLoading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [reloadToken, setReloadToken] = useState(0);

  const load = useCallback(
    (signal: AbortSignal) => {
      if (!canManage) {
        setLoading(false);
        return;
      }
      setLoading(true);
      setError(null);
      listMonitoringAreas({ skip, limit: PAGE_SIZE }, signal)
        .then((results) => {
          setAreas(results);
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
    [canManage, skip],
  );

  useEffect(() => {
    if (isCheckingAuth) {
      return;
    }
    const controller = new AbortController();
    load(controller.signal);
    return () => controller.abort();
  }, [isCheckingAuth, load, reloadToken]);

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
          คุณไม่มีสิทธิ์เข้าถึงหน้าจัดการพื้นที่เฝ้าระวังนี้
        </div>
      </div>
    );
  }

  const hasNextPage = (areas?.length ?? 0) === PAGE_SIZE;
  const hasPrevPage = skip > 0;

  return (
    <div className={styles.page}>
      <div className={styles.headerRow}>
        <h1 className={styles.title}>พื้นที่เฝ้าระวัง</h1>
        <div className={styles.headerActions}>
          <button
            type="button"
            className={styles.refreshButton}
            onClick={() => setReloadToken((token) => token + 1)}
          >
            <IconRefresh className={styles.refreshIcon} />
            รีเฟรช
          </button>
          <Link to="/monitoring-areas/new" className={styles.primaryButton}>
            <IconPlus className={styles.buttonIcon} />
            เพิ่มพื้นที่เฝ้าระวัง
          </Link>
        </div>
      </div>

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

      {!isLoading && !error && areas && areas.length === 0 && (
        <div className={styles.stateBox}>ยังไม่มีพื้นที่เฝ้าระวัง</div>
      )}

      {!isLoading && !error && areas && areas.length > 0 && (
        <>
          <div className={styles.tableWrap}>
            <table className={styles.table}>
              <thead>
                <tr>
                  <th>รหัส / ชื่อพื้นที่</th>
                  <th>จังหวัด / อำเภอ</th>
                  <th>ระยะกันชน (เมตร)</th>
                  <th>สถานะ</th>
                  <th>ขอบเขต</th>
                  <th>รายละเอียด</th>
                </tr>
              </thead>
              <tbody>
                {areas.map((area) => (
                  <AreaRow key={area.monitoring_area_id} area={area} />
                ))}
              </tbody>
            </table>
          </div>

          <ul className={styles.cardList}>
            {areas.map((area) => (
              <AreaCard key={area.monitoring_area_id} area={area} />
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

function ActiveBadge({ isActive }: { isActive: boolean }) {
  return (
    <span
      className={`${styles.statusPill} ${isActive ? styles.active : styles.inactive}`}
      aria-label={isActive ? "สถานะ ใช้งานอยู่" : "สถานะ ปิดใช้งานแล้ว"}
    >
      {isActive ? "ใช้งานอยู่" : "ปิดใช้งานแล้ว"}
    </span>
  );
}

function BoundaryBadge({ area }: { area: MonitoringArea }) {
  const hasBoundary = area.boundary_geojson !== null;
  return <span>{hasBoundary ? "มีขอบเขต" : "ยังไม่มีขอบเขต"}</span>;
}

function AreaRow({ area }: { area: MonitoringArea }) {
  return (
    <tr>
      <td>
        <div>{area.area_code}</div>
        <div className={styles.subtext}>{area.area_name}</div>
      </td>
      <td>
        <div>{area.province_name}</div>
        <div className={styles.subtext}>{area.district_name}</div>
      </td>
      <td>{area.buffer_meter}</td>
      <td>
        <ActiveBadge isActive={area.is_active} />
      </td>
      <td>
        <BoundaryBadge area={area} />
      </td>
      <td>
        <Link className={styles.detailLink} to={`/monitoring-areas/${area.monitoring_area_id}`}>
          ดูรายละเอียด
        </Link>
      </td>
    </tr>
  );
}

function AreaCard({ area }: { area: MonitoringArea }) {
  return (
    <li className={styles.card}>
      <div className={styles.cardHeader}>
        <span className={styles.cardId}>{area.area_code}</span>
        <ActiveBadge isActive={area.is_active} />
      </div>
      <div className={styles.cardRow}>
        <span className={styles.cardLabel}>ชื่อพื้นที่</span>
        <span>{area.area_name}</span>
      </div>
      <div className={styles.cardRow}>
        <span className={styles.cardLabel}>จังหวัด / อำเภอ</span>
        <span>
          {area.province_name} / {area.district_name}
        </span>
      </div>
      <div className={styles.cardRow}>
        <span className={styles.cardLabel}>ขอบเขต</span>
        <BoundaryBadge area={area} />
      </div>
      <Link className={styles.cardDetailLink} to={`/monitoring-areas/${area.monitoring_area_id}`}>
        ดูรายละเอียด
      </Link>
    </li>
  );
}
