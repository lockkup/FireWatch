import type { ComponentType } from "react";
import { Link, useLocation } from "react-router-dom";

import { canAccessMonitoring } from "../../pages/MonitoringAreas/monitoringPresentation";
import { useAuth } from "../../auth/AuthContext";
import {
  IconBell,
  IconBrandFire,
  IconClock,
  IconDocument,
  IconGrid,
  IconLayers,
  IconSettings,
  IconWarningTriangle,
  IconZone,
} from "../icons/Icons";
import styles from "./AppSidebar.module.css";

interface NavItem {
  id: string;
  label: string;
  Icon: ComponentType<{ className?: string }>;
  /** When present, this item is a real route link. Active state is
   * derived from the current URL (via `matchActive`, or an exact match
   * against `to` when `matchActive` is omitted) rather than any local
   * component state. Items without `to` have no committed route yet and
   * render as disabled. */
  to?: string;
  matchActive?: (pathname: string) => boolean;
}

const MAIN_NAV_ITEMS: NavItem[] = [
  { id: "overview", label: "ภาพรวม", Icon: IconGrid, to: "/" },
  {
    id: "map",
    label: "แผนที่เฝ้าระวัง",
    Icon: IconLayers,
    to: "/map",
    matchActive: (pathname) => pathname === "/map" || pathname.startsWith("/map/"),
  },
  { id: "events", label: "เหตุการณ์ไฟ", Icon: IconDocument },
  {
    id: "zones",
    label: "จัดการเขตพื้นที่",
    Icon: IconZone,
    to: "/monitoring-areas",
    matchActive: (pathname) => pathname.startsWith("/monitoring-areas") || pathname.startsWith("/monitoring-zones"),
  },
  { id: "history", label: "ประวัติจุดความร้อน", Icon: IconClock },
  { id: "alerts", label: "การแจ้งเตือน", Icon: IconBell },
  {
    id: "alert-center",
    label: "ศูนย์แจ้งเตือนไฟป่า",
    Icon: IconWarningTriangle,
    to: "/alerts",
    matchActive: (pathname) => pathname === "/alerts" || pathname.startsWith("/alerts/"),
  },
];

const SETTINGS_NAV_ITEM: NavItem = {
  id: "settings",
  label: "ตั้งค่าระบบ",
  Icon: IconSettings,
};

interface AppSidebarProps {
  isOpen: boolean;
  pilotAreaTh: string;
}

function NavButton({ item, pathname }: { item: NavItem; pathname: string }) {
  const Icon = item.Icon;

  if (item.to) {
    const isActive = item.matchActive ? item.matchActive(pathname) : pathname === item.to;
    return (
      <Link
        to={item.to}
        className={`${styles.navItem} ${isActive ? styles.active : ""}`}
        aria-current={isActive ? "page" : undefined}
      >
        <Icon className={styles.navIcon} />
        {item.label}
      </Link>
    );
  }

  return (
    <button type="button" className={`${styles.navItem} ${styles.navItemDisabled}`} disabled>
      <Icon className={styles.navIcon} />
      {item.label}
    </button>
  );
}

export function AppSidebar({ isOpen, pilotAreaTh }: AppSidebarProps) {
  const { user } = useAuth();
  const { pathname } = useLocation();
  // The "จัดการเขตพื้นที่" nav item links to the real Phase 4D monitoring
  // pages, which the committed backend denies to field_officer/viewer at
  // the API level (see monitoringPresentation.ts) -- hidden here for
  // those roles rather than shown as a link that would only ever 403.
  const visibleNavItems = MAIN_NAV_ITEMS.filter(
    (item) => item.id !== "zones" || (user !== null && canAccessMonitoring(user.role)),
  );

  return (
    <aside className={`${styles.sidebar} ${isOpen ? styles.open : ""}`}>
      <div className={styles.brand}>
        <div className={styles.brandMark}>
          <IconBrandFire className={styles.brandIcon} />
        </div>
        <div>
          <div className={styles.brandTitle}>FireWatch</div>
          <div className={styles.brandSubtitle}>Satellite Early Warning</div>
        </div>
      </div>

      <div className={styles.navLabel}>เมนูหลัก</div>
      <nav className={styles.nav}>
        {visibleNavItems.map((item) => (
          <NavButton key={item.id} item={item} pathname={pathname} />
        ))}
      </nav>

      <div className={styles.navLabelSpaced}>ตั้งค่า</div>
      <nav className={styles.nav}>
        <NavButton item={SETTINGS_NAV_ITEM} pathname={pathname} />
      </nav>

      <div className={styles.footer}>
        <div className={styles.systemState}>
          <span className={styles.stateDot} />
          ระบบกำลังทำงาน
        </div>
        <div className={styles.systemNote}>
          พื้นที่นำร่อง
          <br />
          {pilotAreaTh}
        </div>
      </div>
    </aside>
  );
}
