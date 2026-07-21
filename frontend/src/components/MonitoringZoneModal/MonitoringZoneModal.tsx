import { useEffect, useRef, useState } from "react";

import {
  mockZoneDrawOptions,
  mockZoneRiskOptions,
  mockZoneTypeOptions,
  type SavedZone,
  type ZoneDrawType,
} from "../../mocks/mockDashboardData";
import { IconClose } from "../icons/Icons";
import styles from "./MonitoringZoneModal.module.css";

interface MonitoringZoneModalProps {
  isOpen: boolean;
  onClose: () => void;
  onSave: (zone: SavedZone) => void;
}

export function MonitoringZoneModal({ isOpen, onClose, onSave }: MonitoringZoneModalProps) {
  const [drawType, setDrawType] = useState<ZoneDrawType>("polygon");
  const [name, setName] = useState("");
  const [type, setType] = useState(mockZoneTypeOptions[0]);
  const [risk, setRisk] = useState(mockZoneRiskOptions[0]);
  const [note, setNote] = useState("");

  const dialogRef = useRef<HTMLDivElement>(null);
  const nameFieldRef = useRef<HTMLInputElement>(null);
  const previouslyFocusedElementRef = useRef<HTMLElement | null>(null);

  useEffect(() => {
    if (!isOpen) {
      return;
    }

    previouslyFocusedElementRef.current = document.activeElement as HTMLElement | null;
    nameFieldRef.current?.focus();

    return () => {
      previouslyFocusedElementRef.current?.focus();
    };
  }, [isOpen]);

  useEffect(() => {
    if (!isOpen) {
      return;
    }

    function handleKeyDown(event: KeyboardEvent) {
      if (event.key === "Escape") {
        onClose();
        return;
      }

      if (event.key !== "Tab" || !dialogRef.current) {
        return;
      }

      const focusable = dialogRef.current.querySelectorAll<HTMLElement>(
        'button:not([disabled]), [href], input:not([disabled]), select:not([disabled]), textarea:not([disabled]), [tabindex]:not([tabindex="-1"])',
      );
      if (focusable.length === 0) {
        return;
      }

      const first = focusable[0];
      const last = focusable[focusable.length - 1];

      if (event.shiftKey && document.activeElement === first) {
        event.preventDefault();
        last.focus();
      } else if (!event.shiftKey && document.activeElement === last) {
        event.preventDefault();
        first.focus();
      }
    }

    document.addEventListener("keydown", handleKeyDown);
    return () => document.removeEventListener("keydown", handleKeyDown);
  }, [isOpen, onClose]);

  if (!isOpen) {
    return null;
  }

  function resetForm() {
    setDrawType("polygon");
    setName("");
    setType(mockZoneTypeOptions[0]);
    setRisk(mockZoneRiskOptions[0]);
    setNote("");
  }

  function handleSave() {
    onSave({
      name: name.trim() || "เขตพื้นที่ตัวอย่าง",
      type,
      risk,
      note,
      drawType,
    });
    resetForm();
  }

  return (
    <div
      className={styles.backdrop}
      onClick={(event) => {
        if (event.target === event.currentTarget) onClose();
      }}
    >
      <div
        ref={dialogRef}
        className={styles.modal}
        role="dialog"
        aria-modal="true"
        aria-labelledby="zoneModalTitle"
      >
        <div className={styles.header}>
          <h2 id="zoneModalTitle" className={styles.headerTitle}>
            เพิ่มเขตพื้นที่
          </h2>
          <button type="button" className={styles.closeButton} onClick={onClose} aria-label="ปิด">
            <IconClose className={styles.closeIcon} />
          </button>
        </div>

        <div className={styles.body}>
          <div className={styles.drawOptions}>
            {mockZoneDrawOptions.map((option) => (
              <button
                key={option.id}
                type="button"
                className={`${styles.drawOption} ${drawType === option.id ? styles.drawOptionActive : ""}`}
                onClick={() => setDrawType(option.id)}
              >
                {option.label}
              </button>
            ))}
          </div>

          <div className={styles.formGrid}>
            <div className={styles.formField}>
              <label htmlFor="zoneName">ชื่อเขตพื้นที่</label>
              <input
                id="zoneName"
                ref={nameFieldRef}
                value={name}
                onChange={(event) => setName(event.target.value)}
                placeholder="เช่น ป่าชุมชนบ้านขุนน่าน"
              />
            </div>

            <div className={styles.formField}>
              <label htmlFor="zoneType">ประเภทพื้นที่</label>
              <select id="zoneType" value={type} onChange={(event) => setType(event.target.value)}>
                {mockZoneTypeOptions.map((option) => (
                  <option key={option} value={option}>
                    {option}
                  </option>
                ))}
              </select>
            </div>

            <div className={styles.formField}>
              <label htmlFor="zoneRisk">ระดับความสำคัญเริ่มต้น</label>
              <select id="zoneRisk" value={risk} onChange={(event) => setRisk(event.target.value)}>
                {mockZoneRiskOptions.map((option) => (
                  <option key={option} value={option}>
                    {option}
                  </option>
                ))}
              </select>
            </div>

            <div className={styles.formField}>
              <label htmlFor="zoneNote">รายละเอียด</label>
              <textarea
                id="zoneNote"
                value={note}
                onChange={(event) => setNote(event.target.value)}
                placeholder="อธิบายพื้นที่ กฎแจ้งเตือน หรือข้อยกเว้น"
              />
            </div>
          </div>
        </div>

        <div className={styles.actions}>
          <button type="button" className={styles.secondaryButton} onClick={onClose}>
            ยกเลิก
          </button>
          <button type="button" className={styles.primaryButton} onClick={handleSave}>
            บันทึกเขตตัวอย่าง
          </button>
        </div>
      </div>
    </div>
  );
}
