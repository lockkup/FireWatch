import type { ComponentType } from "react";

import {
  IconBell,
  IconBrandFire,
  IconClock,
  IconDocument,
  IconGrid,
  IconLayers,
  IconSettings,
  IconZone,
} from "../icons/Icons";
import styles from "./AppSidebar.module.css";

interface NavItem {
  id: string;
  label: string;
  Icon: ComponentType<{ className?: string }>;
}

const MAIN_NAV_ITEMS: NavItem[] = [
  { id: "overview", label: "ภาพรวม", Icon: IconGrid },
  { id: "map", label: "แผนที่เฝ้าระวัง", Icon: IconLayers },
  { id: "events", label: "เหตุการณ์ไฟ", Icon: IconDocument },
  { id: "zones", label: "จัดการเขตพื้นที่", Icon: IconZone },
  { id: "history", label: "ประวัติจุดความร้อน", Icon: IconClock },
  { id: "alerts", label: "การแจ้งเตือน", Icon: IconBell },
];

const SETTINGS_NAV_ITEM: NavItem = {
  id: "settings",
  label: "ตั้งค่าระบบ",
  Icon: IconSettings,
};

interface AppSidebarProps {
  isOpen: boolean;
  activeNavId: string;
  onNavSelect: (id: string) => void;
  pilotAreaTh: string;
}

function NavButton({
  item,
  isActive,
  onSelect,
}: {
  item: NavItem;
  isActive: boolean;
  onSelect: (id: string) => void;
}) {
  const Icon = item.Icon;
  return (
    <button
      type="button"
      className={`${styles.navItem} ${isActive ? styles.active : ""}`}
      onClick={() => onSelect(item.id)}
    >
      <Icon className={styles.navIcon} />
      {item.label}
    </button>
  );
}

export function AppSidebar({ isOpen, activeNavId, onNavSelect, pilotAreaTh }: AppSidebarProps) {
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
        {MAIN_NAV_ITEMS.map((item) => (
          <NavButton key={item.id} item={item} isActive={activeNavId === item.id} onSelect={onNavSelect} />
        ))}
      </nav>

      <div className={styles.navLabelSpaced}>ตั้งค่า</div>
      <nav className={styles.nav}>
        <NavButton
          item={SETTINGS_NAV_ITEM}
          isActive={activeNavId === SETTINGS_NAV_ITEM.id}
          onSelect={onNavSelect}
        />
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
