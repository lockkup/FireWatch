import { Link } from "react-router-dom";

import { NotificationBell } from "../NotificationBell/NotificationBell";
import { IconMenu, IconPlus, IconRefresh } from "../icons/Icons";
import styles from "./TopHeader.module.css";

interface TopHeaderProps {
  onToggleSidebar: () => void;
  onRefresh: () => void;
  /** Only rendered for roles the committed monitoring-area/zone API
   * actually allows (see monitoringPresentation.ts's canAccessMonitoring)
   * -- omitted entirely for a role that would only ever receive a 403. */
  canManageMonitoringAreas: boolean;
  pilotAreaTh: string;
  pilotAreaEn: string;
}

export function TopHeader({
  onToggleSidebar,
  onRefresh,
  canManageMonitoringAreas,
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
        {canManageMonitoringAreas && (
          <Link to="/monitoring-areas" className={styles.primaryButton}>
            <IconPlus className={styles.buttonIcon} />
            เพิ่มเขตพื้นที่
          </Link>
        )}
      </div>
    </header>
  );
}
