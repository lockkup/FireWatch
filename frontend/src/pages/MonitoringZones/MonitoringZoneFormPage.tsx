import { useCallback, useEffect, useMemo, useState, type FormEvent } from "react";
import { Link, useNavigate, useParams } from "react-router-dom";

import { listAreaTypes, type AreaType } from "../../api/areaTypes";
import { ApiError } from "../../api/client";
import {
  createMonitoringZone,
  getMonitoringZone,
  updateMonitoringZone,
  type MonitoringZone,
  type MonitoringZoneCreatePayload,
  type MonitoringZoneGeometryType,
  type MonitoringZoneUpdatePayload,
} from "../../api/monitoringZones";
import { useAuth } from "../../auth/AuthContext";
import {
  EMPTY_GEOMETRY_EDITOR_VALUE,
  GEOMETRY_EDITOR_ACTIVE_INTERACTION_MESSAGE,
  type GeometryEditorInteractionState,
  type GeometryEditorValue,
} from "../../components/MonitoringGeometryEditor/geometryEditorValue";
import { MonitoringGeometryEditor } from "../../components/MonitoringGeometryEditor/MonitoringGeometryEditor";
import { MonitoringGeometryPreview, type PreviewGeometry } from "../../components/MonitoringGeometryPreview/MonitoringGeometryPreview";
import { canAccessMonitoring, GEOMETRY_TYPE_OPTIONS } from "../MonitoringAreas/monitoringPresentation";
import styles from "./MonitoringZoneFormPage.module.css";

// Mirrors backend/app/core/constants.py exactly (kept in sync by hand --
// no shared codegen exists between backend and frontend for these limits).
const ZONE_NAME_MAX_LENGTH = 150;
const ALERT_ACTION_MAX_LENGTH = 100;
const LATITUDE_MIN = -90;
const LATITUDE_MAX = 90;
const LONGITUDE_MIN = -180;
const LONGITUDE_MAX = 180;
const RISK_SCORE_ADJUSTMENT_MIN = -100;
const RISK_SCORE_ADJUSTMENT_MAX = 100;

interface ZoneFormState {
  areaTypeId: string;
  zoneName: string;
  geometryType: MonitoringZoneGeometryType;
  geojsonText: string;
  centerLatitude: string;
  centerLongitude: string;
  radiusMeter: string;
  bufferMeter: string;
  riskScoreAdjustment: string;
  priority: string;
  alertAction: string;
  isActive: boolean;
}

function emptyForm(): ZoneFormState {
  return {
    areaTypeId: "",
    zoneName: "",
    geometryType: "polygon",
    geojsonText: "",
    centerLatitude: "",
    centerLongitude: "",
    radiusMeter: "",
    bufferMeter: "",
    riskScoreAdjustment: "0",
    priority: "0",
    alertAction: "",
    isActive: true,
  };
}

function formFromZone(zone: MonitoringZone): ZoneFormState {
  return {
    areaTypeId: String(zone.area_type_id),
    zoneName: zone.zone_name,
    geometryType: zone.geometry_type as MonitoringZoneGeometryType,
    geojsonText: zone.geometry_type === "circle" ? "" : JSON.stringify(zone.geometry_geojson, null, 2),
    centerLatitude: zone.geometry_type === "circle" ? String(zone.center_latitude) : "",
    centerLongitude: zone.geometry_type === "circle" ? String(zone.center_longitude) : "",
    radiusMeter: zone.radius_meter !== null ? String(zone.radius_meter) : "",
    bufferMeter: zone.buffer_meter !== null ? String(zone.buffer_meter) : "",
    riskScoreAdjustment: String(zone.risk_score_adjustment),
    priority: String(zone.priority),
    alertAction: zone.alert_action ?? "",
    isActive: zone.is_active,
  };
}

function tryParseGeojson(text: string): { ok: true; value: Record<string, unknown> } | { ok: false } {
  try {
    const parsed: unknown = JSON.parse(text);
    if (parsed && typeof parsed === "object" && !Array.isArray(parsed)) {
      return { ok: true, value: parsed as Record<string, unknown> };
    }
    return { ok: false };
  } catch {
    return { ok: false };
  }
}

function safeMutationErrorMessage(caught: unknown): string {
  if (caught instanceof ApiError) {
    if (caught.status === 422 || caught.status === 503) {
      return caught.message;
    }
    if (caught.status === 403) {
      return "คุณไม่มีสิทธิ์ดำเนินการนี้";
    }
    if (caught.status === 404) {
      return "ไม่พบเขตพื้นที่หรือพื้นที่เฝ้าระวังที่อ้างอิง";
    }
    return "เกิดข้อผิดพลาด กรุณาลองใหม่อีกครั้ง";
  }
  return "เกิดข้อผิดพลาด กรุณาลองใหม่อีกครั้ง";
}

interface ZoneFormPageProps {
  mode: "create" | "edit";
}

export function MonitoringZoneFormPage({ mode }: ZoneFormPageProps) {
  const params = useParams<{ areaId: string; zoneId: string }>();
  const navigate = useNavigate();

  const { user, status } = useAuth();
  const isCheckingAuth = status === "loading";
  const canManage = user !== null && canAccessMonitoring(user.role);

  const numericAreaId = Number(params.areaId);
  const numericZoneId = Number(params.zoneId);

  const [form, setForm] = useState<ZoneFormState>(emptyForm());
  const [initialForm, setInitialForm] = useState<ZoneFormState | null>(null);
  const [loadedZone, setLoadedZone] = useState<MonitoringZone | null>(null);

  const [isLoading, setLoading] = useState(mode === "edit");
  const [loadError, setLoadError] = useState<string | null>(null);

  const [areaTypes, setAreaTypes] = useState<AreaType[] | null>(null);
  const [areaTypesError, setAreaTypesError] = useState<string | null>(null);
  const [areaTypesLoading, setAreaTypesLoading] = useState(true);

  const [validationError, setValidationError] = useState<string | null>(null);
  const [submitError, setSubmitError] = useState<string | null>(null);
  const [isSubmitting, setSubmitting] = useState(false);
  const [interactionState, setInteractionState] = useState<GeometryEditorInteractionState>("idle");
  const isInteracting = interactionState !== "idle";

  const effectiveMonitoringAreaId = mode === "create" ? numericAreaId : loadedZone?.monitoring_area_id ?? null;

  const loadAreaTypes = useCallback((signal?: AbortSignal) => {
    setAreaTypesLoading(true);
    setAreaTypesError(null);
    listAreaTypes({ limit: 100 }, signal)
      .then((results) => {
        setAreaTypes(results);
        setAreaTypesLoading(false);
      })
      .catch((caught: unknown) => {
        if (caught instanceof DOMException && caught.name === "AbortError") {
          return;
        }
        setAreaTypesError(safeMutationErrorMessage(caught));
        setAreaTypesLoading(false);
      });
  }, []);

  const loadZone = useCallback(
    (signal?: AbortSignal) => {
      if (mode !== "edit" || !Number.isInteger(numericZoneId) || numericZoneId <= 0) {
        return;
      }
      setLoading(true);
      setLoadError(null);
      getMonitoringZone(numericZoneId, signal)
        .then((zone) => {
          const next = formFromZone(zone);
          setLoadedZone(zone);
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
    [mode, numericZoneId],
  );

  useEffect(() => {
    if (isCheckingAuth) {
      return;
    }
    if (!canManage) {
      setAreaTypesLoading(false);
      return;
    }
    const controller = new AbortController();
    loadAreaTypes(controller.signal);
    return () => controller.abort();
  }, [isCheckingAuth, canManage, loadAreaTypes]);

  useEffect(() => {
    if (isCheckingAuth) {
      return;
    }
    if (!canManage) {
      setLoading(false);
      return;
    }
    const controller = new AbortController();
    loadZone(controller.signal);
    return () => controller.abort();
  }, [isCheckingAuth, canManage, loadZone]);

  const previewGeometry: PreviewGeometry | null = useMemo(() => {
    if (form.geometryType === "circle") {
      const lat = Number(form.centerLatitude);
      const lng = Number(form.centerLongitude);
      const radius = Number(form.radiusMeter);
      if (!Number.isFinite(lat) || !Number.isFinite(lng) || !Number.isFinite(radius)) {
        return null;
      }
      return { kind: "circle", centerLatitude: lat, centerLongitude: lng, radiusMeter: radius };
    }
    const parsed = tryParseGeojson(form.geojsonText);
    if (!parsed.ok) {
      return null;
    }
    return { kind: form.geometryType, geojson: parsed.value };
  }, [form.geometryType, form.geojsonText, form.centerLatitude, form.centerLongitude, form.radiusMeter]);

  // The map editor and the raw-GeoJSON/number fallback fields below
  // both read from and write to this same `form` state -- there is no
  // second, independent copy of the draft geometry anywhere, so the
  // two views of it can never silently disagree (Phase 6.1E-R3
  // requirement M.16).
  const editorValue: GeometryEditorValue = useMemo(() => {
    if (form.geometryType === "circle") {
      const lat = Number(form.centerLatitude);
      const lng = Number(form.centerLongitude);
      const radius = Number(form.radiusMeter);
      return {
        geojson: null,
        centerLatitude: form.centerLatitude !== "" && Number.isFinite(lat) ? lat : null,
        centerLongitude: form.centerLongitude !== "" && Number.isFinite(lng) ? lng : null,
        radiusMeter: form.radiusMeter !== "" && Number.isFinite(radius) ? radius : null,
      };
    }
    const parsed = tryParseGeojson(form.geojsonText);
    return {
      ...EMPTY_GEOMETRY_EDITOR_VALUE,
      geojson: parsed.ok ? (parsed.value as unknown as GeometryEditorValue["geojson"]) : null,
    };
  }, [form.geometryType, form.geojsonText, form.centerLatitude, form.centerLongitude, form.radiusMeter]);

  function handleEditorChange(next: GeometryEditorValue) {
    if (form.geometryType === "circle") {
      setForm((current) => ({
        ...current,
        centerLatitude: next.centerLatitude !== null ? String(next.centerLatitude) : "",
        centerLongitude: next.centerLongitude !== null ? String(next.centerLongitude) : "",
        radiusMeter: next.radiusMeter !== null ? String(next.radiusMeter) : "",
      }));
      return;
    }
    setForm((current) => ({
      ...current,
      geojsonText: next.geojson !== null ? JSON.stringify(next.geojson, null, 2) : "",
    }));
  }

  function currentTypeHasUnsavedGeometry(): boolean {
    if (form.geometryType === "circle") {
      return form.centerLatitude.trim() !== "" || form.centerLongitude.trim() !== "" || form.radiusMeter.trim() !== "";
    }
    return form.geojsonText.trim() !== "";
  }

  function handleGeometryTypeChange(nextType: MonitoringZoneGeometryType) {
    if (nextType === form.geometryType) {
      return;
    }
    if (currentTypeHasUnsavedGeometry()) {
      const confirmed = window.confirm(
        "การเปลี่ยนรูปแบบเขตพื้นที่จะล้างรูปทรงที่วาดไว้สำหรับรูปแบบเดิม ต้องการดำเนินการต่อหรือไม่?",
      );
      if (!confirmed) {
        return;
      }
    }
    setForm((current) => ({
      ...current,
      geometryType: nextType,
      geojsonText: "",
      centerLatitude: "",
      centerLongitude: "",
      radiusMeter: "",
    }));
  }

  function validate(): string | null {
    if (form.areaTypeId.trim() === "") {
      return "กรุณาเลือกประเภทพื้นที่";
    }
    if (form.zoneName.trim().length === 0) {
      return "กรุณากรอกชื่อเขตพื้นที่";
    }
    if (form.zoneName.trim().length > ZONE_NAME_MAX_LENGTH) {
      return `ชื่อเขตพื้นที่ต้องไม่เกิน ${ZONE_NAME_MAX_LENGTH} ตัวอักษร`;
    }

    if (form.geometryType === "polygon" || form.geometryType === "line") {
      const parsed = tryParseGeojson(form.geojsonText);
      if (!parsed.ok) {
        return "รูปแบบ GeoJSON ไม่ถูกต้อง (ไม่สามารถแปลงเป็น JSON ได้)";
      }
    }
    if (form.geometryType === "line") {
      const buffer = Number(form.bufferMeter);
      if (!Number.isFinite(buffer) || buffer <= 0) {
        return "กรุณากรอกระยะกันชน (buffer) มากกว่า 0";
      }
    }
    if (form.geometryType === "circle") {
      const lat = Number(form.centerLatitude);
      const lng = Number(form.centerLongitude);
      const radius = Number(form.radiusMeter);
      if (!Number.isFinite(lat) || lat < LATITUDE_MIN || lat > LATITUDE_MAX) {
        return `ละติจูดต้องอยู่ระหว่าง ${LATITUDE_MIN} ถึง ${LATITUDE_MAX}`;
      }
      if (!Number.isFinite(lng) || lng < LONGITUDE_MIN || lng > LONGITUDE_MAX) {
        return `ลองจิจูดต้องอยู่ระหว่าง ${LONGITUDE_MIN} ถึง ${LONGITUDE_MAX}`;
      }
      if (!Number.isFinite(radius) || radius <= 0) {
        return "กรุณากรอกรัศมี (radius) มากกว่า 0";
      }
    }

    const riskScoreAdjustment = Number(form.riskScoreAdjustment);
    if (
      !Number.isFinite(riskScoreAdjustment) ||
      riskScoreAdjustment < RISK_SCORE_ADJUSTMENT_MIN ||
      riskScoreAdjustment > RISK_SCORE_ADJUSTMENT_MAX
    ) {
      return `ค่าปรับคะแนนความเสี่ยงต้องอยู่ระหว่าง ${RISK_SCORE_ADJUSTMENT_MIN} ถึง ${RISK_SCORE_ADJUSTMENT_MAX}`;
    }
    if (!Number.isInteger(Number(form.priority))) {
      return "ลำดับความสำคัญ (priority) ต้องเป็นจำนวนเต็ม";
    }
    if (form.alertAction.trim().length > ALERT_ACTION_MAX_LENGTH) {
      return `คำแนะนำการแจ้งเตือนต้องไม่เกิน ${ALERT_ACTION_MAX_LENGTH} ตัวอักษร`;
    }
    if (mode === "create" && (!Number.isInteger(numericAreaId) || numericAreaId <= 0)) {
      return "ไม่พบพื้นที่เฝ้าระวังที่อ้างอิง";
    }
    return null;
  }

  function geometryDidChange(): boolean {
    if (!initialForm) {
      return true;
    }
    if (form.geometryType !== initialForm.geometryType) {
      return true;
    }
    if (form.geometryType === "circle") {
      return (
        form.centerLatitude !== initialForm.centerLatitude ||
        form.centerLongitude !== initialForm.centerLongitude ||
        form.radiusMeter !== initialForm.radiusMeter
      );
    }
    if (form.geometryType === "line") {
      return form.geojsonText !== initialForm.geojsonText || form.bufferMeter !== initialForm.bufferMeter;
    }
    return form.geojsonText !== initialForm.geojsonText;
  }

  function buildGeometryFields(): Record<string, unknown> {
    if (form.geometryType === "circle") {
      return {
        geometry_type: "circle",
        center_latitude: Number(form.centerLatitude),
        center_longitude: Number(form.centerLongitude),
        radius_meter: Number(form.radiusMeter),
      };
    }
    const parsed = tryParseGeojson(form.geojsonText);
    const geojson = parsed.ok ? parsed.value : {};
    if (form.geometryType === "line") {
      return { geometry_type: "line", geojson, buffer_meter: Number(form.bufferMeter) };
    }
    return { geometry_type: "polygon", geojson };
  }

  async function handleSubmit(event: FormEvent) {
    event.preventDefault();
    // An unconfirmed Leaflet Draw gesture may not yet be reflected in
    // `form` (see MonitoringGeometryEditor's onChange contract) --
    // submitting now could persist stale geometry. The submit button is
    // disabled for this too, but this also blocks a same-effect Enter-key
    // form submission (Phase 6.1E-R3F2).
    if (isInteracting) {
      return;
    }
    setSubmitError(null);

    const problem = validate();
    if (problem) {
      setValidationError(problem);
      return;
    }
    setValidationError(null);
    setSubmitting(true);

    const alertActionTrimmed = form.alertAction.trim();

    try {
      if (mode === "create") {
        const payload = {
          monitoring_area_id: numericAreaId,
          area_type_id: Number(form.areaTypeId),
          zone_name: form.zoneName.trim(),
          risk_score_adjustment: Number(form.riskScoreAdjustment),
          priority: Number(form.priority),
          alert_action: alertActionTrimmed === "" ? null : alertActionTrimmed,
          is_active: form.isActive,
          ...buildGeometryFields(),
        } as MonitoringZoneCreatePayload;
        const created = await createMonitoringZone(payload);
        navigate(`/monitoring-zones/${created.zone_id}`);
        return;
      }

      const changes: MonitoringZoneUpdatePayload = {};
      if (initialForm) {
        if (Number(form.areaTypeId) !== Number(initialForm.areaTypeId)) {
          changes.area_type_id = Number(form.areaTypeId);
        }
        if (form.zoneName.trim() !== initialForm.zoneName) {
          changes.zone_name = form.zoneName.trim();
        }
        if (Number(form.riskScoreAdjustment) !== Number(initialForm.riskScoreAdjustment)) {
          changes.risk_score_adjustment = Number(form.riskScoreAdjustment);
        }
        if (Number(form.priority) !== Number(initialForm.priority)) {
          changes.priority = Number(form.priority);
        }
        if (form.isActive !== initialForm.isActive) {
          changes.is_active = form.isActive;
        }
        const initialAlertAction = initialForm.alertAction.trim();
        if (alertActionTrimmed !== initialAlertAction) {
          // Explicit null clears alert_action -- distinct from omitting
          // the key (leave unchanged), matching the one nullable field
          // on the backend's MonitoringZoneUpdate schema.
          changes.alert_action = alertActionTrimmed === "" ? null : alertActionTrimmed;
        }
        if (geometryDidChange()) {
          Object.assign(changes, buildGeometryFields());
        }
      }

      if (Object.keys(changes).length === 0) {
        setSubmitError("ไม่มีการเปลี่ยนแปลงข้อมูล");
        setSubmitting(false);
        return;
      }

      const updated = await updateMonitoringZone(numericZoneId, changes);
      navigate(`/monitoring-zones/${updated.zone_id}`);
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
          <button type="button" className={styles.retryButton} onClick={() => loadZone()}>
            ลองใหม่อีกครั้ง
          </button>
        </div>
      </div>
    );
  }

  const backHref = mode === "edit" ? `/monitoring-zones/${numericZoneId}` : `/monitoring-areas/${numericAreaId}`;
  const currentAreaTypeId = mode === "edit" ? loadedZone?.area_type_id ?? null : null;

  return (
    <div className={styles.page}>
      <Link to={backHref} className={styles.backLink}>
        ← กลับ
      </Link>

      <h1 className={styles.title}>{mode === "create" ? "เพิ่มเขตพื้นที่" : "แก้ไขเขตพื้นที่"}</h1>
      {effectiveMonitoringAreaId !== null && (
        <p className={styles.areaReference}>พื้นที่เฝ้าระวัง: #{effectiveMonitoringAreaId} (ไม่สามารถเปลี่ยนแปลงได้)</p>
      )}

      <div className={styles.formLayout}>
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
            <label htmlFor="zone-area-type">ประเภทพื้นที่</label>
            {areaTypesLoading && <p className={styles.muted}>กำลังโหลดประเภทพื้นที่…</p>}
            {!areaTypesLoading && areaTypesError && (
              <div className={styles.inlineError} role="alert">
                <span>{areaTypesError}</span>
                <button type="button" onClick={() => loadAreaTypes()} className={styles.retryButtonSmall}>
                  ลองใหม่
                </button>
              </div>
            )}
            {!areaTypesLoading && !areaTypesError && areaTypes && areaTypes.length === 0 && (
              <p className={styles.muted}>ยังไม่มีประเภทพื้นที่ในระบบ กรุณาติดต่อผู้ดูแลระบบ</p>
            )}
            {!areaTypesLoading && !areaTypesError && areaTypes && areaTypes.length > 0 && (
              <select
                id="zone-area-type"
                value={form.areaTypeId}
                onChange={(event) => setForm((current) => ({ ...current, areaTypeId: event.target.value }))}
              >
                <option value="">-- เลือกประเภทพื้นที่ --</option>
                {areaTypes.map((areaType) => {
                  const disabled = !areaType.is_active && areaType.area_type_id !== currentAreaTypeId;
                  return (
                    <option key={areaType.area_type_id} value={areaType.area_type_id} disabled={disabled}>
                      {areaType.type_name}
                      {!areaType.is_active ? " (ปิดใช้งานแล้ว)" : ""}
                    </option>
                  );
                })}
              </select>
            )}
          </div>

          <div className={styles.field}>
            <label htmlFor="zone-name">ชื่อเขตพื้นที่</label>
            <input
              id="zone-name"
              value={form.zoneName}
              maxLength={ZONE_NAME_MAX_LENGTH}
              onChange={(event) => setForm((current) => ({ ...current, zoneName: event.target.value }))}
            />
          </div>

          <div className={styles.field}>
            <label htmlFor="zone-geometry-type">รูปแบบเขตพื้นที่</label>
            <select
              id="zone-geometry-type"
              value={form.geometryType}
              onChange={(event) => handleGeometryTypeChange(event.target.value as MonitoringZoneGeometryType)}
            >
              {GEOMETRY_TYPE_OPTIONS.map((option) => (
                <option key={option.value} value={option.value}>
                  {option.label}
                </option>
              ))}
            </select>
          </div>

          <div className={styles.field}>
            <label>วาดรูปทรงบนแผนที่</label>
            <MonitoringGeometryEditor
              mode={form.geometryType === "polygon" ? "zone_polygon" : form.geometryType === "circle" ? "zone_circle" : "zone_line"}
              value={editorValue}
              onChange={handleEditorChange}
              onInteractionChange={setInteractionState}
            />
            {isInteracting && (
              <div className={styles.activeInteractionNotice} role="status" aria-live="polite">
                {GEOMETRY_EDITOR_ACTIVE_INTERACTION_MESSAGE}
              </div>
            )}
          </div>

          {(form.geometryType === "polygon" || form.geometryType === "line") && (
            <div className={styles.field}>
              <label htmlFor="zone-geojson">ข้อมูล GeoJSON</label>
              <textarea
                id="zone-geojson"
                className={styles.geojsonTextarea}
                value={form.geojsonText}
                onChange={(event) => setForm((current) => ({ ...current, geojsonText: event.target.value }))}
                placeholder='{"type": "Polygon", "coordinates": [[[101.0, 19.5], ...]]}'
                spellCheck={false}
              />
            </div>
          )}

          {form.geometryType === "line" && (
            <div className={styles.field}>
              <label htmlFor="zone-buffer">ระยะกันชน (buffer_meter)</label>
              <input
                id="zone-buffer"
                type="number"
                min={0}
                step="any"
                value={form.bufferMeter}
                onChange={(event) => setForm((current) => ({ ...current, bufferMeter: event.target.value }))}
              />
            </div>
          )}

          {form.geometryType === "circle" && (
            <>
              <div className={styles.field}>
                <label htmlFor="zone-center-lat">ละติจูดจุดศูนย์กลาง</label>
                <input
                  id="zone-center-lat"
                  type="number"
                  min={LATITUDE_MIN}
                  max={LATITUDE_MAX}
                  step="any"
                  value={form.centerLatitude}
                  onChange={(event) => setForm((current) => ({ ...current, centerLatitude: event.target.value }))}
                />
              </div>
              <div className={styles.field}>
                <label htmlFor="zone-center-lng">ลองจิจูดจุดศูนย์กลาง</label>
                <input
                  id="zone-center-lng"
                  type="number"
                  min={LONGITUDE_MIN}
                  max={LONGITUDE_MAX}
                  step="any"
                  value={form.centerLongitude}
                  onChange={(event) => setForm((current) => ({ ...current, centerLongitude: event.target.value }))}
                />
              </div>
              <div className={styles.field}>
                <label htmlFor="zone-radius">รัศมี (เมตร)</label>
                <input
                  id="zone-radius"
                  type="number"
                  min={0}
                  step="any"
                  value={form.radiusMeter}
                  onChange={(event) => setForm((current) => ({ ...current, radiusMeter: event.target.value }))}
                />
              </div>
            </>
          )}

          <div className={styles.field}>
            <label htmlFor="zone-risk-adjustment">ค่าปรับคะแนนความเสี่ยง</label>
            <input
              id="zone-risk-adjustment"
              type="number"
              min={RISK_SCORE_ADJUSTMENT_MIN}
              max={RISK_SCORE_ADJUSTMENT_MAX}
              value={form.riskScoreAdjustment}
              onChange={(event) => setForm((current) => ({ ...current, riskScoreAdjustment: event.target.value }))}
            />
          </div>

          <div className={styles.field}>
            <label htmlFor="zone-priority">ลำดับความสำคัญ (priority)</label>
            <input
              id="zone-priority"
              type="number"
              step={1}
              value={form.priority}
              onChange={(event) => setForm((current) => ({ ...current, priority: event.target.value }))}
            />
          </div>

          <div className={styles.field}>
            <label htmlFor="zone-alert-action">คำแนะนำการแจ้งเตือน (ไม่บังคับ)</label>
            <input
              id="zone-alert-action"
              value={form.alertAction}
              maxLength={ALERT_ACTION_MAX_LENGTH}
              onChange={(event) => setForm((current) => ({ ...current, alertAction: event.target.value }))}
            />
          </div>

          <div className={styles.checkboxField}>
            <label htmlFor="zone-active">
              <input
                id="zone-active"
                type="checkbox"
                checked={form.isActive}
                onChange={(event) => setForm((current) => ({ ...current, isActive: event.target.checked }))}
              />
              เปิดใช้งานเขตพื้นที่นี้
            </label>
          </div>

          <div className={styles.formActions}>
            <button type="submit" className={styles.primaryButton} disabled={isSubmitting || isInteracting}>
              {isSubmitting ? "กำลังบันทึก…" : "บันทึก"}
            </button>
          </div>
        </form>

        <div className={styles.previewColumn}>
          <h2 className={styles.previewTitle}>ตัวอย่างรูปทรง (ใช้อ้างอิงเท่านั้น)</h2>
          <MonitoringGeometryPreview geometry={previewGeometry} />
        </div>
      </div>
    </div>
  );
}
