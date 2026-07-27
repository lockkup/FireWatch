import { useState } from "react";
import { Outlet } from "react-router-dom";

import { AppSidebar } from "../../components/AppSidebar/AppSidebar";
import { IconMenu } from "../../components/icons/Icons";
import { NotificationBell } from "../../components/NotificationBell/NotificationBell";
import styles from "./MonitoringLayout.module.css";

/** Shell for the /monitoring-areas and /monitoring-zones routes (Phase
 * 4D) -- reuses AppSidebar exactly as AlertsLayout does, for visual and
 * structural consistency, without modifying AlertsLayout or
 * DashboardLayout themselves. */
export function MonitoringLayout() {
  const [isSidebarOpen, setSidebarOpen] = useState(false);

  return (
    <div className={styles.app}>
      <AppSidebar
        isOpen={isSidebarOpen}
        activeNavId="zones"
        onNavSelect={() => undefined}
        pilotAreaTh="อำเภอเฉลิมพระเกียรติ จังหวัดน่าน"
      />

      <div className={styles.main}>
        <div className={styles.topBar}>
          <button
            type="button"
            className={styles.mobileMenuButton}
            onClick={() => setSidebarOpen((open) => !open)}
            aria-label="เปิดเมนู"
          >
            <IconMenu className={styles.mobileMenuIcon} />
          </button>
          <div className={styles.topBarSpacer} />
          <NotificationBell />
        </div>

        <section className={styles.content}>
          <Outlet />
        </section>
      </div>
    </div>
  );
}
