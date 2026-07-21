import type { FireEventMock } from "../../mocks/mockDashboardData";
import styles from "./EventTable.module.css";

interface EventTableProps {
  events: FireEventMock[];
  selectedEventId: string | null;
  onSelectEvent: (event: FireEventMock) => void;
}

export function EventTable({ events, selectedEventId, onSelectEvent }: EventTableProps) {
  return (
    <article className={styles.card}>
      <div className={styles.head}>
        <div>
          <h2 className={styles.heading}>เหตุการณ์ล่าสุด</h2>
          <span className={styles.subheading}>เรียงตามระดับความเสี่ยงและเวลาที่ตรวจพบ</span>
        </div>
        <button type="button" className={styles.viewAllButton}>
          ดูทั้งหมด
        </button>
      </div>

      <div className={styles.tableWrap}>
        <table className={styles.table}>
          <thead>
            <tr>
              <th>เหตุการณ์</th>
              <th>พื้นที่</th>
              <th>ตรวจพบ</th>
              <th>คะแนน AI</th>
              <th>ระดับ</th>
              <th>สถานะ</th>
            </tr>
          </thead>
          <tbody>
            {events.map((event) => (
              <tr
                key={event.id}
                className={event.id === selectedEventId ? styles.selectedRow : undefined}
                onClick={() => onSelectEvent(event)}
                onKeyDown={(keyboardEvent) => {
                  if (keyboardEvent.key === "Enter" || keyboardEvent.key === " ") {
                    keyboardEvent.preventDefault();
                    onSelectEvent(event);
                  }
                }}
                tabIndex={0}
                role="button"
                aria-label={`ดูรายละเอียดเหตุการณ์ ${event.title} (${event.id})`}
              >
                <td>
                  <div className={styles.eventName}>{event.title}</div>
                  <div className={styles.subtext}>{event.id}</div>
                </td>
                <td>
                  <div>{event.area}</div>
                  <div className={styles.subtext}>{event.location}</div>
                </td>
                <td>{event.time}</td>
                <td>
                  <strong>{event.score}/100</strong>
                </td>
                <td>
                  <span className={`${styles.riskPill} ${styles[event.risk]}`}>{event.riskText}</span>
                </td>
                <td>
                  <span className={`${styles.statusTag} ${styles[event.statusKey]}`}>{event.status}</span>
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </article>
  );
}
