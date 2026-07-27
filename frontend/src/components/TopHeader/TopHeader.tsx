import { NotificationBell } from "../NotificationBell/NotificationBell";
import { IconMenu, IconPlus, IconRefresh } from "../icons/Icons";
import styles from "./TopHeader.module.css";

interface TopHeaderProps {
  onToggleSidebar: () => void;
  onRefresh: () => void;
  onOpenZoneModal: () => void;
  pilotAreaTh: string;
  pilotAreaEn: string;
}

export function TopHeader({
  onToggleSidebar,
  onRefresh,
  onOpenZoneModal,
  pilotAreaTh,
  pilotAreaEn,
}: TopHeaderProps) {
  return (
    <header className={styles.topbar}>
      <div className={styles.left}>
        <button type="button" className={styles.mobileMenu} onClick={onToggleSidebar} aria-label="เปิดเมนู">
          <IconMenu className={styles.mobileMenuIcon} />
        </button>

        <div className={styles.titleGroup}>
          <h1 className={styles.pageTitle}>ศูนย์เฝ้าระวังไฟป่า</h1>
          <div className={styles.pageSubtitle}>{pilotAreaTh} · วิเคราะห์ด้วย AI และข้อมูลดาวเทียม</div>
          <div className={styles.pageSubtitleEn}>{pilotAreaEn}</div>
        </div>
      </div>

      <div className={styles.actions}>
        <NotificationBell />
        <button type="button" className={styles.secondaryButton} onClick={onRefresh}>
          <IconRefresh className={styles.buttonIcon} />
          อัปเดตข้อมูล
        </button>
        <button type="button" className={styles.primaryButton} onClick={onOpenZoneModal}>
          <IconPlus className={styles.buttonIcon} />
          เพิ่มเขตพื้นที่
        </button>
      </div>
    </header>
  );
}
