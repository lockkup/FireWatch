import { useCallback, useEffect, useState, type FormEvent } from "react";
import { Link, useNavigate, useParams } from "react-router-dom";

import { ApiError } from "../../api/client";
import {
  createMonitoringArea,
  getMonitoringArea,
  updateMonitoringArea,
  type MonitoringAreaCreatePayload,
  type MonitoringAreaUpdatePayload,
} from "../../api/monitoringAreas";
import { useAuth } from "../../auth/AuthContext";
import { canAccessMonitoring } from "./monitoringPresentation";
import styles from "./MonitoringAreaFormPage.module.css";

// Mirrors backend/app/core/constants.py exactly (MONITORING_AREA_*_MAX_LENGTH,
// MONITORING_AREA_BUFFER_METER_MIN) -- kept in sync by hand, since there is
// no shared codegen between backend and frontend for these limits.
const AREA_CODE_MAX_LENGTH = 50;
const AREA_NAME_MAX_LENGTH = 150;
const PROVINCE_NAME_MAX_LENGTH = 100;
const DISTRICT_NAME_MAX_LENGTH = 100;
const BUFFER_METER_MIN = 0;

interface FormState {
  areaCode: string;
  areaName: string;
  provinceName: string;
  districtName: string;
  bufferMeter: string;
  isActive: boolean;
}

const EMPTY_FORM: FormState = {
  areaCode: "",
  areaName: "",
  provinceName: "",
  districtName: "",
  bufferMeter: "0",
  isActive: true,
};

function safeMutationErrorMessage(caught: unknown): string {
  if (caught instanceof ApiError) {
    if (caught.status === 409) {
      return "มีรหัสพื้นที่นี้อยู่แล้วในระบบ กรุณาใช้รหัสอื่น";
    }
    if (caught.status === 422 || caught.status === 503) {
      return caught.message;
    }
    if (caught.status === 403) {
      return "คุณไม่มีสิทธิ์ดำเนินการนี้";
    }
    if (caught.status === 404) {
      return "ไม่พบพื้นที่เฝ้าระวังนี้";
    }
    return "เกิดข้อผิดพลาด กรุณาลองใหม่อีกครั้ง";
  }
  return "เกิดข้อผิดพลาด กรุณาลองใหม่อีกครั้ง";
}

function validate(form: FormState): string | null {
  if (form.areaCode.trim().length === 0) {
    return "กรุณากรอกรหัสพื้นที่";
  }
  if (form.areaCode.trim().length > AREA_CODE_MAX_LENGTH) {
    return `รหัสพื้นที่ต้องไม่เกิน ${AREA_CODE_MAX_LENGTH} ตัวอักษร`;
  }
  if (form.areaName.trim().length === 0) {
    return "กรุณากรอกชื่อพื้นที่";
  }
  if (form.areaName.trim().length > AREA_NAME_MAX_LENGTH) {
    return `ชื่อพื้นที่ต้องไม่เกิน ${AREA_NAME_MAX_LENGTH} ตัวอักษร`;
  }
  if (form.provinceName.trim().length === 0) {
    return "กรุณากรอกจังหวัด";
  }
  if (form.provinceName.trim().length > PROVINCE_NAME_MAX_LENGTH) {
    return `ชื่อจังหวัดต้องไม่เกิน ${PROVINCE_NAME_MAX_LENGTH} ตัวอักษร`;
  }
  if (form.districtName.trim().length === 0) {
    return "กรุณากรอกอำเภอ";
  }
  if (form.districtName.trim().length > DISTRICT_NAME_MAX_LENGTH) {
    return `ชื่ออำเภอต้องไม่เกิน ${DISTRICT_NAME_MAX_LENGTH} ตัวอักษร`;
  }
  const bufferMeter = Number(form.bufferMeter);
  if (!Number.isFinite(bufferMeter) || bufferMeter < BUFFER_METER_MIN) {
    return `ระยะกันชนต้องเป็นตัวเลขตั้งแต่ ${BUFFER_METER_MIN} ขึ้นไป`;
  }
  return null;
}

export function MonitoringAreaFormPage({ mode }: { mode: "create" | "edit" }) {
  const { areaId } = useParams<{ areaId: string }>();
  const navigate = useNavigate();
  const { user, status } = useAuth();
  const isCheckingAuth = status === "loading";
  const canManage = user !== null && canAccessMonitoring(user.role);
  const numericAreaId = Number(areaId);

  const [form, setForm] = useState<FormState>(EMPTY_FORM);
  const [initialForm, setInitialForm] = useState<FormState | null>(null);
  const [isLoading, setLoading] = useState(mode === "edit");
  const [loadError, setLoadError] = useState<string | null>(null);
  const [validationError, setValidationError] = useState<string | null>(null);
  const [submitError, setSubmitError] = useState<string | null>(null);
  const [isSubmitting, setSubmitting] = useState(false);

  const load = useCallback(
    (signal?: AbortSignal) => {
      if (mode !== "edit" || !Number.isInteger(numericAreaId) || numericAreaId <= 0) {
        return;
      }
      setLoading(true);
      setLoadError(null);
      getMonitoringArea(numericAreaId, signal)
        .then((area) => {
          const next: FormState = {
            areaCode: area.area_code,
            areaName: area.area_name,
            provinceName: area.province_name,
            districtName: area.district_name,
            bufferMeter: String(area.buffer_meter),
            isActive: area.is_active,
          };
          setForm(next);
          setInitialForm(next);
          setLoading(false);
        })
        .catch((caught: unknown) => {
          if (caught instanceof DOMException && caught.name === "AbortError") {
            return;
          }
          setLoadError(safeMutationErrorMessage(caught));
          setLoading(false);
        });
    },
    [mode, numericAreaId],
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

  async function handleSubmit(event: FormEvent) {
    event.preventDefault();
    setSubmitError(null);

    const problem = validate(form);
    if (problem) {
      setValidationError(problem);
      return;
    }
    setValidationError(null);
    setSubmitting(true);

    const bufferMeter = Number(form.bufferMeter);

    try {
      if (mode === "create") {
        const payload: MonitoringAreaCreatePayload = {
          area_code: form.areaCode.trim(),
          area_name: form.areaName.trim(),
          province_name: form.provinceName.trim(),
          district_name: form.districtName.trim(),
          buffer_meter: bufferMeter,
          is_active: form.isActive,
        };
        const created = await createMonitoringArea(payload);
        navigate(`/monitoring-areas/${created.monitoring_area_id}`);
        return;
      }

      const changes: MonitoringAreaUpdatePayload = {};
      if (initialForm) {
        if (form.areaCode.trim() !== initialForm.areaCode) changes.area_code = form.areaCode.trim();
        if (form.areaName.trim() !== initialForm.areaName) changes.area_name = form.areaName.trim();
        if (form.provinceName.trim() !== initialForm.provinceName) changes.province_name = form.provinceName.trim();
        if (form.districtName.trim() !== initialForm.districtName) changes.district_name = form.districtName.trim();
        if (bufferMeter !== Number(initialForm.bufferMeter)) changes.buffer_meter = bufferMeter;
        if (form.isActive !== initialForm.isActive) changes.is_active = form.isActive;
      }

      if (Object.keys(changes).length === 0) {
        setSubmitError("ไม่มีการเปลี่ยนแปลงข้อมูล");
        setSubmitting(false);
        return;
      }

      const updated = await updateMonitoringArea(numericAreaId, changes);
      navigate(`/monitoring-areas/${updated.monitoring_area_id}`);
    } catch (caught) {
      setSubmitError(safeMutationErrorMessage(caught));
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

  if (mode === "edit" && isLoading) {
    return (
      <div className={styles.page}>
        <div className={styles.stateBox} role="status" aria-live="polite">
          กำลังโหลดข้อมูล…
        </div>
      </div>
    );
  }

  if (mode === "edit" && loadError) {
    return (
      <div className={styles.page}>
        <div className={styles.stateBox} role="alert">
          <p>{loadError}</p>
          <button type="button" className={styles.retryButton} onClick={() => load()}>
            ลองใหม่อีกครั้ง
          </button>
        </div>
      </div>
    );
  }

  return (
    <div className={styles.page}>
      <Link to={mode === "edit" ? `/monitoring-areas/${numericAreaId}` : "/monitoring-areas"} className={styles.backLink}>
        ← กลับ
      </Link>

      <h1 className={styles.title}>{mode === "create" ? "เพิ่มพื้นที่เฝ้าระวัง" : "แก้ไขพื้นที่เฝ้าระวัง"}</h1>
      <p className={styles.boundaryNote}>
        ขอบเขตพื้นที่ (boundary) เป็นข้อมูลที่นำเข้าและดูแลโดยกระบวนการของระบบส่วนกลางเท่านั้น
        ไม่สามารถแก้ไขผ่านฟอร์มนี้ได้
      </p>

      <form className={styles.form} onSubmit={handleSubmit} noValidate>
        {validationError && (
          <div className={styles.validationError} role="alert">
            {validationError}
          </div>
        )}
        {submitError && (
          <div className={styles.validationError} role="alert">
            {submitError}
          </div>
        )}

        <div className={styles.field}>
          <label htmlFor="area-code">รหัสพื้นที่</label>
          <input
            id="area-code"
            value={form.areaCode}
            maxLength={AREA_CODE_MAX_LENGTH}
            onChange={(event) => setForm((current) => ({ ...current, areaCode: event.target.value }))}
          />
        </div>

        <div className={styles.field}>
          <label htmlFor="area-name">ชื่อพื้นที่</label>
          <input
            id="area-name"
            value={form.areaName}
            maxLength={AREA_NAME_MAX_LENGTH}
            onChange={(event) => setForm((current) => ({ ...current, areaName: event.target.value }))}
          />
        </div>

        <div className={styles.field}>
          <label htmlFor="area-province">จังหวัด</label>
          <input
            id="area-province"
            value={form.provinceName}
            maxLength={PROVINCE_NAME_MAX_LENGTH}
            onChange={(event) => setForm((current) => ({ ...current, provinceName: event.target.value }))}
          />
        </div>

        <div className={styles.field}>
          <label htmlFor="area-district">อำเภอ</label>
          <input
            id="area-district"
            value={form.districtName}
            maxLength={DISTRICT_NAME_MAX_LENGTH}
            onChange={(event) => setForm((current) => ({ ...current, districtName: event.target.value }))}
          />
        </div>

        <div className={styles.field}>
          <label htmlFor="area-buffer">ระยะกันชน (เมตร)</label>
          <input
            id="area-buffer"
            type="number"
            min={BUFFER_METER_MIN}
            step="any"
            value={form.bufferMeter}
            onChange={(event) => setForm((current) => ({ ...current, bufferMeter: event.target.value }))}
          />
        </div>

        <div className={styles.checkboxField}>
          <label htmlFor="area-active">
            <input
              id="area-active"
              type="checkbox"
              checked={form.isActive}
              onChange={(event) => setForm((current) => ({ ...current, isActive: event.target.checked }))}
            />
            เปิดใช้งานพื้นที่นี้
          </label>
        </div>

        <div className={styles.actions}>
          <button type="submit" className={styles.primaryButton} disabled={isSubmitting}>
            {isSubmitting ? "กำลังบันทึก…" : "บันทึก"}
          </button>
        </div>
      </form>
    </div>
  );
}
