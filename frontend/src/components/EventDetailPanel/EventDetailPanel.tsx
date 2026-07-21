import type { FireEventMock } from "../../mocks/mockDashboardData";
import { IconCheck, IconLayers } from "../icons/Icons";
import styles from "./EventDetailPanel.module.css";

interface EventDetailPanelProps {
  event: FireEventMock | null;
  onOrdinary: () => void;
  onConfirm: () => void;
  onDispatch: () => void;
  actionMessage: string | null;
}

export function EventDetailPanel({ event, onOrdinary, onConfirm, onDispatch, actionMessage }: EventDetailPanelProps) {
  if (!event) {
    return (
      <aside className={styles.panel}>
        <div className={styles.empty}>
          <IconLayers className={styles.emptyIcon} />
          <h3>เลือกจุดบนแผนที่</h3>
          <p>กดที่จุดความร้อนหรือรายการเหตุการณ์ เพื่อดูคะแนน AI สาเหตุ และการดำเนินการ</p>
        </div>
      </aside>
    );
  }

  return (
    <aside className={styles.panel}>
      <div className={styles.header}>
        <div>
          <h3 className={styles.title}>{event.title}</h3>
          <div className={styles.id}>{event.id}</div>
        </div>
        <span className={`${styles.riskPill} ${styles[event.risk]}`}>{event.riskText}</span>
      </div>

      <section className={styles.section}>
        <div className={styles.sectionTitle}>ข้อมูลจุดตรวจพบ</div>
        <div className={styles.infoGrid}>
          <div>
            <div className={styles.infoLabel}>ประเภทพื้นที่</div>
            <div className={styles.infoValue}>{event.area}</div>
          </div>
          <div>
            <div className={styles.infoLabel}>จำนวนจุด</div>
            <div className={styles.infoValue}>{event.count} จุด</div>
          </div>
          <div>
            <div className={styles.infoLabel}>ตรวจพบล่าสุด</div>
            <div className={styles.infoValue}>{event.time}</div>
          </div>
          <div>
            <div className={styles.infoLabel}>ค่า FRP</div>
            <div className={styles.infoValue}>{event.frp} MW</div>
          </div>
          <div className={styles.infoFull}>
            <div className={styles.infoLabel}>ตำแหน่ง</div>
            <div className={styles.infoValue}>{event.location}</div>
          </div>
        </div>
      </section>

      <section className={styles.section}>
        <div className={styles.sectionTitle}>ผลวิเคราะห์อัตโนมัติ</div>
        <div className={styles.scoreBox}>
          <div className={styles.scoreNumber}>{event.score}</div>
          <div className={styles.scoreCopy}>
            <strong>มีแนวโน้มเป็นไฟป่า {event.probability}%</strong>
            <span>คะแนนนี้เป็นผลวิเคราะห์เบื้องต้นจากข้อมูลสาธิต</span>
          </div>
        </div>
      </section>

      <section className={styles.section}>
        <div className={styles.sectionTitle}>เหตุผลที่ระบบแจ้งเตือน</div>
        <ul className={styles.reasonList}>
          {event.reasons.map((reason) => (
            <li key={reason}>
              <IconCheck className={styles.reasonIcon} />
              <span>{reason}</span>
            </li>
          ))}
        </ul>
      </section>

      <div className={styles.actions}>
        <button type="button" className={styles.secondaryButton} onClick={onOrdinary}>
          เป็นกองไฟทั่วไป
        </button>
        <button type="button" className={styles.dangerButton} onClick={onConfirm}>
          ยืนยันเหตุไฟ
        </button>
        <button type="button" className={styles.primaryButtonFull} onClick={onDispatch}>
          ส่งทีมตรวจสอบทันที
        </button>
      </div>

      {actionMessage && <div className={styles.actionMessage}>{actionMessage}</div>}
    </aside>
  );
}
