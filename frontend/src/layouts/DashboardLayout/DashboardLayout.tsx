import { useState } from "react";

import { AppSidebar } from "../../components/AppSidebar/AppSidebar";
import { EventDetailPanel } from "../../components/EventDetailPanel/EventDetailPanel";
import { EventTable } from "../../components/EventTable/EventTable";
import { IconCheck, IconFireOutline, IconLayers, IconWarningTriangle } from "../../components/icons/Icons";
import { MonitoringMapCard } from "../../components/MonitoringMapCard/MonitoringMapCard";
import { MonitoringZoneModal } from "../../components/MonitoringZoneModal/MonitoringZoneModal";
import { SummaryCard } from "../../components/SummaryCard/SummaryCard";
import { TopHeader } from "../../components/TopHeader/TopHeader";
import {
  mockFireEvents,
  mockInitialLastUpdate,
  mockPilotArea,
  mockSummaryStats,
  type FireEventMock,
  type RiskFilterValue,
  type SavedZone,
} from "../../mocks/mockDashboardData";
import styles from "./DashboardLayout.module.css";

export function DashboardLayout() {
  const [isSidebarOpen, setSidebarOpen] = useState(false);
  const [activeNavId, setActiveNavId] = useState("overview");
  const [riskFilter, setRiskFilter] = useState<RiskFilterValue>("all");
  const [selectedEvent, setSelectedEvent] = useState<FireEventMock | null>(null);
  const [isZoneModalOpen, setZoneModalOpen] = useState(false);
  const [lastUpdate, setLastUpdate] = useState(mockInitialLastUpdate);
  const [actionMessage, setActionMessage] = useState<string | null>(null);
  const [zoneSavedMessage, setZoneSavedMessage] = useState<string | null>(null);

  const filteredEvents =
    riskFilter === "all" ? mockFireEvents : mockFireEvents.filter((event) => event.risk === riskFilter);

  function handleNavSelect(id: string) {
    setActiveNavId(id);
    if (id === "zones") {
      setZoneModalOpen(true);
    }
  }

  function handleRefresh() {
    const now = new Date();
    const time = now.toLocaleTimeString("th-TH", { hour: "2-digit", minute: "2-digit" });
    setLastUpdate(`${time} น.`);
  }

  function handleSelectEvent(event: FireEventMock) {
    setSelectedEvent(event);
    setActionMessage(null);
  }

  function handleSaveZone(zone: SavedZone) {
    setZoneModalOpen(false);
    setZoneSavedMessage(`บันทึกเขต "${zone.name}" (${zone.type}) เรียบร้อยแล้ว — ข้อมูลสาธิต`);
  }

  return (
    <div className={styles.app}>
      <AppSidebar
        isOpen={isSidebarOpen}
        activeNavId={activeNavId}
        onNavSelect={handleNavSelect}
        pilotAreaTh={mockPilotArea.th}
      />

      <div className={styles.main}>
        <TopHeader
          onToggleSidebar={() => setSidebarOpen((open) => !open)}
          onRefresh={handleRefresh}
          onOpenZoneModal={() => setZoneModalOpen(true)}
          pilotAreaTh={mockPilotArea.th}
          pilotAreaEn={mockPilotArea.en}
        />

        <section className={styles.content}>
          <div className={styles.demoBanner}>
            <IconWarningTriangle className={styles.demoBannerIcon} />
            <div>
              <strong>หน้าตัวอย่างสำหรับทดสอบ UI</strong>
              <br />
              จุดความร้อน ขอบเขตพื้นที่ และผลวิเคราะห์ในหน้านี้เป็นข้อมูลสาธิต ยังไม่ได้เชื่อมต่อข้อมูลดาวเทียมจริง
            </div>
          </div>

          {zoneSavedMessage && <div className={styles.saveNotice}>{zoneSavedMessage}</div>}

          <div className={styles.statsGrid}>
            <SummaryCard
              label="จุดความร้อนวันนี้"
              value={String(mockSummaryStats.hotspotsToday)}
              meta={mockSummaryStats.hotspotsMeta}
              icon={<IconFireOutline />}
              accent="red"
            />
            <SummaryCard
              label="เหตุความเสี่ยงสูง"
              value={String(mockSummaryStats.highRiskEvents)}
              meta={mockSummaryStats.highRiskMeta}
              icon={<IconWarningTriangle />}
              accent="orange"
            />
            <SummaryCard
              label="พื้นที่ติดตาม"
              value={String(mockSummaryStats.monitoredZones)}
              meta={mockSummaryStats.monitoredZonesMeta}
              icon={<IconLayers />}
              accent="blue"
            />
            <SummaryCard
              label="สถานะระบบ"
              value={mockSummaryStats.systemStatus}
              meta={`อัปเดตล่าสุด ${lastUpdate}`}
              icon={<IconCheck />}
              accent="green"
              variant="status"
            />
          </div>

          <div className={styles.workspace}>
            <div>
              <MonitoringMapCard
                riskFilter={riskFilter}
                onRiskFilterChange={setRiskFilter}
                events={filteredEvents}
                selectedEventId={selectedEvent?.id ?? null}
                onSelectEvent={handleSelectEvent}
              />
              <EventTable
                events={filteredEvents}
                selectedEventId={selectedEvent?.id ?? null}
                onSelectEvent={handleSelectEvent}
              />
            </div>

            <EventDetailPanel
              event={selectedEvent}
              actionMessage={actionMessage}
              onOrdinary={() => setActionMessage("บันทึกว่าเป็นกองไฟทั่วไปแล้ว — ข้อมูลสาธิต")}
              onConfirm={() => setActionMessage("ยืนยันเหตุไฟแล้ว — ข้อมูลสาธิต")}
              onDispatch={() => setActionMessage("ส่งคำขอตรวจสอบพื้นที่แล้ว — ข้อมูลสาธิต")}
            />
          </div>
        </section>
      </div>

      <MonitoringZoneModal isOpen={isZoneModalOpen} onClose={() => setZoneModalOpen(false)} onSave={handleSaveZone} />
    </div>
  );
}
