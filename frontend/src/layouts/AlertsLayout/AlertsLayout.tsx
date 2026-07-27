import { useState } from "react";
import { Outlet } from "react-router-dom";

import { AppSidebar } from "../../components/AppSidebar/AppSidebar";
import { IconMenu } from "../../components/icons/Icons";
import { NotificationBell } from "../../components/NotificationBell/NotificationBell";
import styles from "./AlertsLayout.module.css";

/** Shell for the /alerts routes (Phase 4A) -- reuses AppSidebar exactly
 * as Dashboard's own DashboardLayout does, for visual consistency,
 * without modifying DashboardLayout itself (which remains
 * self-contained at "/"). The top bar (Phase 4B) carries the
 * notification bell at every breakpoint, plus a mobile-only sidebar
 * toggle; each page under <Outlet/> still renders its own title/actions. */
export function AlertsLayout() {
  const [isSidebarOpen, setSidebarOpen] = useState(false);

  return (
    <div className={styles.app}>
      <AppSidebar isOpen={isSidebarOpen} activeNavId="alert-center" onNavSelect={() => undefined} pilotAreaTh="อำเภอเฉลิมพระเกียรติ จังหวัดน่าน" />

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
