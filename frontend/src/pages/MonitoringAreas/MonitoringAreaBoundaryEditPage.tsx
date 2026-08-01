import { useCallback, useEffect, useState } from "react";
import { Link, useParams } from "react-router-dom";

import { ApiError } from "../../api/client";
import {
  getMonitoringArea,
  updateMonitoringAreaBoundary,
  type MonitoringArea,
} from "../../api/monitoringAreas";
import { useAuth } from "../../auth/AuthContext";
import {
  EMPTY_GEOMETRY_EDITOR_VALUE,
  GEOMETRY_EDITOR_ACTIVE_INTERACTION_MESSAGE,
  type GeometryEditorInteractionState,
  type GeometryEditorValue,
} from "../../components/MonitoringGeometryEditor/geometryEditorValue";
import { MonitoringGeometryEditor } from "../../components/MonitoringGeometryEditor/MonitoringGeometryEditor";
import { canAccessMonitoring } from "./monitoringPresentation";
import styles from "./MonitoringAreaBoundaryEditPage.module.css";

function safeErrorMessage(caught: unknown): { status: number; message: string } {
  if (caught instanceof ApiError) {
    if (caught.status === 403) {
      return { status: 403, message: "คุณไม่มีสิทธิ์ดำเนินการนี้" };
    }
    if (caught.status === 404) {
      return { status: 404, message: "ไม่พบพื้นที่เฝ้าระวังนี้" };
    }
    if (caught.status === 409) {
      return {
        status: 409,
        message: "ขอบเขตพื้นที่นี้ถูกแก้ไขโดยผู้อื่นแล้ว กรุณาโหลดข้อมูลใหม่แล้วลองอีกครั้ง",
      };
    }
    if (caught.status === 422) {
      return { status: 422, message: "รูปทรงขอบเขตที่วาดไม่ถูกต้อง กรุณาตรวจสอบและลองใหม่อีกครั้ง" };
    }
    if (caught.status === 503) {
      return { status: 503, message: "ไม่สามารถบันทึกขอบเขตพื้นที่ได้ในขณะนี้ กรุณาลองใหม่อีกครั้ง" };
    }
    return { status: caught.status, message: caught.message };
  }
  return { status: 0, message: "เกิดข้อผิดพลาด กรุณาลองใหม่อีกครั้ง" };
}

function valueFromArea(area: MonitoringArea): GeometryEditorValue {
  return {
    ...EMPTY_GEOMETRY_EDITOR_VALUE,
    geojson: (area.boundary_geojson as GeometryEditorValue["geojson"]) ?? null,
  };
}

export function MonitoringAreaBoundaryEditPage() {
  const { areaId } = useParams<{ areaId: string }>();
  const { user, status } = useAuth();
  const numericAreaId = Number(areaId);
  const isCheckingAuth = status === "loading";
  const canManage = user !== null && canAccessMonitoring(user.role);

  const [area, setArea] = useState<MonitoringArea | null>(null);
  const [isLoading, setLoading] = useState(true);
  const [loadError, setLoadError] = useState<{ status: number; message: string } | null>(null);

  const [draft, setDraft] = useState<GeometryEditorValue>(EMPTY_GEOMETRY_EDITOR_VALUE);
  const [lastSavedDraft, setLastSavedDraft] = useState<GeometryEditorValue>(EMPTY_GEOMETRY_EDITOR_VALUE);
  const [interactionState, setInteractionState] = useState<GeometryEditorInteractionState>("idle");

  const [isSubmitting, setSubmitting] = useState(false);
  const [submitError, setSubmitError] = useState<{ status: number; message: string } | null>(null);
  const [saveSucceeded, setSaveSucceeded] = useState(false);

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
          const value = valueFromArea(result);
          setDraft(value);
          setLastSavedDraft(value);
          setLoading(false);
        })
        .catch((caught: unknown) => {
          if (caught instanceof DOMException && caught.name === "AbortError") {
            return;
          }
          setLoadError(safeErrorMessage(caught));
          setLoading(false);
        });
    },
    [numericAreaId],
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

  const hasDraft = draft.geojson !== null;
  const hasUnsavedChange = JSON.stringify(draft) !== JSON.stringify(lastSavedDraft);
  const isInteracting = interactionState !== "idle";

  // Phase 6.1E-R3F2: warn before a full page unload (refresh, close,
  // address-bar navigation) whenever leaving would silently discard an
  // unconfirmed Leaflet gesture or a confirmed-but-unsaved draft. Never
  // warns for a clean, saved state.
  useEffect(() => {
    function handleBeforeUnload(event: BeforeUnloadEvent) {
      if (isInteracting || hasUnsavedChange) {
        event.preventDefault();
        event.returnValue = "";
      }
    }
    window.addEventListener("beforeunload", handleBeforeUnload);
    return () => window.removeEventListener("beforeunload", handleBeforeUnload);
  }, [isInteracting, hasUnsavedChange]);

  // Same protection for in-app navigation (the back link below), using
  // this codebase's existing window.confirm convention for "are you
  // sure" gates (see MonitoringGeometryEditor's replace-geometry and
  // geometry-type-change confirmations).
  function confirmLeaveIfUnsafe(): boolean {
    if (isInteracting) {
      return window.confirm("กำลังแก้ไขรูปทรงอยู่และยังไม่ได้ยืนยัน ต้องการออกจากหน้านี้หรือไม่?");
    }
    if (hasUnsavedChange) {
      return window.confirm("มีการเปลี่ยนแปลงที่ยังไม่ได้บันทึกลงระบบ ต้องการออกจากหน้านี้หรือไม่?");
    }
    return true;
  }

  function handleResetDraft() {
    setDraft(lastSavedDraft);
  }

  async function handleSave() {
    if (!area || draft.geojson === null) {
      return;
    }
    setSubmitting(true);
    setSubmitError(null);
    setSaveSucceeded(false);
    try {
      const updated = await updateMonitoringAreaBoundary(area.monitoring_area_id, {
        geojson: draft.geojson as unknown as Record<string, unknown>,
        expected_boundary_version: area.boundary_version,
      });
      setArea(updated);
      const value = valueFromArea(updated);
      setDraft(value);
      setLastSavedDraft(value);
      setSaveSucceeded(true);
    } catch (caught) {
      setSubmitError(safeErrorMessage(caught));
    } finally {
      setSubmitting(false);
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
        <BackLink areaId={areaId} />
        <div className={styles.stateBox} role="status" aria-live="polite">
          กำลังโหลดข้อมูล…
        </div>
      </div>
    );
  }

  if (loadError) {
    return (
      <div className={styles.page}>
        <BackLink areaId={areaId} />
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
      <BackLink areaId={String(area.monitoring_area_id)} />

      <h1 className={styles.title}>วาด/แก้ไขขอบเขตพื้นที่</h1>
      <p className={styles.subtitle}>
        {area.area_name} ({area.area_code})
      </p>

      <p className={styles.statusLine}>
        {area.boundary_geojson === null ? "ยังไม่มีข้อมูลขอบเขตสำหรับพื้นที่นี้" : "มีข้อมูลขอบเขตสำหรับพื้นที่นี้แล้ว"}
      </p>

      {submitError && (
        <div className={styles.errorNotice} role="alert">
          {submitError.message}
        </div>
      )}

      {saveSucceeded && !hasUnsavedChange && !isInteracting && (
        <div className={styles.successNotice} role="status">
          บันทึกขอบเขตพื้นที่เรียบร้อยแล้ว
        </div>
      )}

      {isInteracting && (
        <div className={styles.activeInteractionNotice} role="status" aria-live="polite">
          {GEOMETRY_EDITOR_ACTIVE_INTERACTION_MESSAGE}
        </div>
      )}

      {hasUnsavedChange && (
        <div className={styles.unsavedNotice} role="status" aria-live="polite">
          มีการแก้ไขที่ยังไม่ได้บันทึกลงระบบ
        </div>
      )}

      {!hasDraft && (
        <div className={styles.validationError} role="alert">
          กรุณาวาดรูปหลายเหลี่ยม (Polygon) บนแผนที่ก่อนบันทึก
        </div>
      )}

      <MonitoringGeometryEditor
        mode="area_boundary"
        value={draft}
        onChange={setDraft}
        onInteractionChange={setInteractionState}
        heightPx={480}
      />

      <div className={styles.formActions}>
        <button
          type="button"
          className={styles.primaryButton}
          disabled={!hasDraft || !hasUnsavedChange || isSubmitting || isInteracting}
          onClick={() => void handleSave()}
        >
          {isSubmitting ? "กำลังบันทึก…" : "บันทึกลงระบบ"}
        </button>
        <button
          type="button"
          className={styles.secondaryButton}
          disabled={isSubmitting || !hasUnsavedChange || isInteracting}
          onClick={handleResetDraft}
        >
          คืนค่าล่าสุดที่บันทึกไว้
        </button>
        <Link
          to={`/monitoring-areas/${area.monitoring_area_id}`}
          className={styles.secondaryButtonLink}
          onClick={(event) => {
            if (!confirmLeaveIfUnsafe()) {
              event.preventDefault();
            }
          }}
        >
          ยกเลิก / กลับ
        </Link>
      </div>
    </div>
  );
}

function BackLink({ areaId }: { areaId: string | undefined }) {
  return (
    <Link to={areaId ? `/monitoring-areas/${areaId}` : "/monitoring-areas"} className={styles.backLink}>
      ← กลับไปยังรายละเอียดพื้นที่เฝ้าระวัง
    </Link>
  );
}
