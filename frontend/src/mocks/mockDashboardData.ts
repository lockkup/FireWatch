/**
 * Mock data only — no backend API is wired up yet (Phase 1: Project
 * Foundation). Replace with real API calls once the corresponding
 * backend endpoints exist.
 */

export const mockPilotArea = {
  th: "อำเภอเฉลิมพระเกียรติ จังหวัดน่าน",
  en: "Chaloem Phra Kiat District, Nan Province",
};

export type RiskLevel = "critical" | "high" | "medium" | "low" | "watch";
export type RiskFilterValue = "all" | "critical" | "high" | "medium";
export type EventStatusKey = "urgent" | "analyzing" | "watch";

export interface FireEventMock {
  id: string;
  title: string;
  area: string;
  location: string;
  time: string;
  score: number;
  probability: number;
  risk: RiskLevel;
  riskText: string;
  status: string;
  statusKey: EventStatusKey;
  count: number;
  frp: number;
  reasons: string[];
  lat: number;
  lng: number;
}

export const mockFireEvents: FireEventMock[] = [
  {
    id: "EVENT-0001",
    title: "เหตุไฟต้องสงสัยในเขตป่า",
    area: "เขตป่า",
    location: "ตำบลขุนน่าน อำเภอเฉลิมพระเกียรติ จังหวัดน่าน",
    time: "13:36 น.",
    score: 88,
    probability: 87,
    risk: "critical",
    riskText: "วิกฤต",
    status: "แจ้งเร่งด่วน",
    statusKey: "urgent",
    count: 4,
    frp: 31.4,
    reasons: [
      "จุดความร้อนอยู่ในเขตป่า",
      "ตรวจพบ 4 จุดภายในระยะใกล้เคียง",
      "ไม่พบข้อมูลการเผาที่ได้รับอนุญาต",
      "ค่าความร้อนมีแนวโน้มสูงขึ้น",
    ],
    lat: 19.54,
    lng: 101.1,
  },
  {
    id: "EVENT-0002",
    title: "จุดความร้อนใกล้แนวชุมชน",
    area: "เขตชุมชนติดป่า",
    location: "ตำบลห้วยโก๋น อำเภอเฉลิมพระเกียรติ จังหวัดน่าน",
    time: "12:58 น.",
    score: 74,
    probability: 69,
    risk: "high",
    riskText: "สูง",
    status: "กำลังวิเคราะห์",
    statusKey: "analyzing",
    count: 2,
    frp: 18.7,
    reasons: [
      "อยู่ใกล้เขตป่าและชุมชน",
      "ตรวจพบมากกว่าหนึ่งจุด",
      "ยังไม่พบข้อมูลแหล่งความร้อนประจำ",
      "ควรตรวจสอบทิศทางลมเพิ่มเติม",
    ],
    lat: 19.59,
    lng: 101.02,
  },
  {
    id: "EVENT-0003",
    title: "ความร้อนภายในพื้นที่โรงงาน",
    area: "เขตโรงงาน",
    location: "พื้นที่อุตสาหกรรมสาธิต อำเภอเฉลิมพระเกียรติ จังหวัดน่าน",
    time: "11:42 น.",
    score: 46,
    probability: 24,
    risk: "medium",
    riskText: "ปานกลาง",
    status: "เฝ้าระวัง",
    statusKey: "watch",
    count: 1,
    frp: 9.2,
    reasons: [
      "จุดอยู่ภายในเขตโรงงานที่ลงทะเบียน",
      "ตรวจพบเพียงหนึ่งจุด",
      "ค่า FRP อยู่ในช่วงเฝ้าระวัง",
      "ยังไม่พบการขยายออกนอกพื้นที่โรงงาน",
    ],
    lat: 19.565,
    lng: 101.065,
  },
];

/**
 * All geometry below (district boundary + monitoring zones) is mock
 * demonstration data for UI testing only — not an official administrative
 * boundary. See `mockGeoDisclaimer`, which is surfaced in the map's popups.
 */
export const mockGeoDisclaimer = "ข้อมูลขอบเขตและพื้นที่สาธิตสำหรับทดสอบ UI ไม่ใช่ขอบเขตทางราชการ";

export const mockMapCenter: [number, number] = [19.56, 101.07];
export const mockMapZoom = 11;

/**
 * Tile source is configurable here so it can be swapped for another
 * provider or self-hosted tiles before production, without touching the
 * map component itself.
 */
export const mockMapTileSource = {
  url: "https://tile.openstreetmap.org/{z}/{x}/{y}.png",
  attribution: "© OpenStreetMap contributors",
};

export const mockDistrictBoundary: [number, number][] = [
  [19.66, 100.98],
  [19.65, 101.09],
  [19.6, 101.17],
  [19.5, 101.18],
  [19.45, 101.09],
  [19.47, 100.99],
  [19.55, 100.94],
];

export type ZoneLayerId = "forest" | "factory" | "community" | "watch";

export interface MockMonitoringZone {
  id: string;
  name: string;
  type: string;
  zoneLayerId: ZoneLayerId;
  shape: "polygon" | "circle" | "line";
  color: string;
  positions?: [number, number][];
  center?: [number, number];
  radiusMeters?: number;
  riskLevel: RiskLevel;
  riskText: string;
}

export const mockMonitoringZones: MockMonitoringZone[] = [
  {
    id: "ZONE-FOREST-01",
    name: "เขตป่าขุนน่าน",
    type: "เขตป่า",
    zoneLayerId: "forest",
    shape: "polygon",
    color: "#2d8a57",
    positions: [
      [19.64, 101.075],
      [19.61, 101.145],
      [19.52, 101.16],
      [19.48, 101.105],
      [19.52, 101.075],
      [19.59, 101.055],
    ],
    riskLevel: "high",
    riskText: "สูง",
  },
  {
    id: "ZONE-FACTORY-01",
    name: "เขตโรงงานสาธิต",
    type: "เขตโรงงาน",
    zoneLayerId: "factory",
    shape: "circle",
    color: "#7b7d85",
    center: [19.565, 101.065],
    radiusMeters: 850,
    riskLevel: "low",
    riskText: "ต่ำ",
  },
  {
    id: "ZONE-COMMUNITY-01",
    name: "เขตชุมชนห้วยโก๋น",
    type: "เขตชุมชน",
    zoneLayerId: "community",
    shape: "polygon",
    color: "#2e7dd7",
    positions: [
      [19.615, 100.985],
      [19.61, 101.035],
      [19.565, 101.04],
      [19.55, 100.995],
      [19.575, 100.975],
    ],
    riskLevel: "watch",
    riskText: "เฝ้าระวัง",
  },
  {
    id: "ZONE-WATCH-01",
    name: "แนวเฝ้าระวังชายแดน",
    type: "แนวเฝ้าระวัง",
    zoneLayerId: "watch",
    shape: "line",
    color: "#8a63d2",
    positions: [
      [19.66, 100.98],
      [19.6, 100.96],
      [19.52, 100.95],
      [19.47, 100.97],
    ],
    riskLevel: "watch",
    riskText: "เฝ้าระวัง",
  },
];

export interface SummaryStats {
  hotspotsToday: number;
  hotspotsMeta: string;
  highRiskEvents: number;
  highRiskMeta: string;
  monitoredZones: number;
  monitoredZonesMeta: string;
  systemStatus: string;
}

export const mockSummaryStats: SummaryStats = {
  hotspotsToday: 7,
  hotspotsMeta: "เพิ่มขึ้น 2 จุดจากรอบก่อน",
  highRiskEvents: 2,
  highRiskMeta: "รอตรวจสอบเร่งด่วน",
  monitoredZones: 12,
  monitoredZonesMeta: "ป่า 5 · ชุมชน 4 · อื่น ๆ 3",
  systemStatus: "ปกติ",
};

export const mockInitialLastUpdate = "13:45 น.";

export const mockZoneTypeOptions = [
  "เขตป่า",
  "เขตป่าอนุรักษ์",
  "เขตเกษตร",
  "เขตโรงงาน",
  "เขตชุมชน",
  "เขตบ่อขยะ",
  "เขตเฝ้าระวังพิเศษ",
  "เขตอื่น ๆ",
];

export const mockZoneRiskOptions = ["สูง", "ปานกลาง", "ต่ำ"];

export type ZoneDrawType = "polygon" | "circle" | "line";

export const mockZoneDrawOptions: { id: ZoneDrawType; label: string }[] = [
  { id: "polygon", label: "วาด Polygon" },
  { id: "circle", label: "จุดและรัศมี" },
  { id: "line", label: "เส้นและ Buffer" },
];

export interface SavedZone {
  name: string;
  type: string;
  risk: string;
  note: string;
  drawType: ZoneDrawType;
}
