# FireWatch

ระบบตรวจจับจุดความร้อน วิเคราะห์ความเสี่ยง และแจ้งเตือนไฟป่าจากข้อมูลดาวเทียม สำหรับพื้นที่นำร่องอำเภอเฉลิมพระเกียรติ จังหวัดน่าน

ระบบใช้ข้อมูลจุดความร้อนจากดาวเทียมร่วมกับข้อมูลประเภทพื้นที่ สภาพอากาศ ประวัติการเกิดไฟ แหล่งความร้อนประจำ และการอนุญาตเผา เพื่อช่วยแยกเหตุไฟป่าออกจากการก่อไฟทั่วไป โรงงาน เตาเผา และกิจกรรมอื่นที่อาจก่อให้เกิดความร้อน

> ข้อมูลดาวเทียมเป็นข้อมูลชี้เป้า ระบบไม่ควรถือว่าจุดความร้อนทุกจุดเป็นไฟป่าโดยอัตโนมัติ

## ข้อมูลโปรเจกต์

```text
Application name: FireWatch
Project directory: D:\FireWatch
Repository name: firewatch
Frontend package name: firewatch-frontend
Backend package name: firewatch-backend
MySQL database: firewatch_db
MySQL application user: firewatch_app
Frontend development port: 5174
Backend API port: 10010
Production web port: 8100
Android App ID: com.firewatch.app
```

## ขอบเขตและการแยกจาก GUTS ESS

FireWatch เป็นโปรเจกต์ใหม่ทั้งหมดและต้องแยกจาก GUTS ESS ทั้งไฟล์ ฐานข้อมูล Environment, Migration, Service, Port และ Deployment

ให้ทำงานเฉพาะภายในโฟลเดอร์:

```text
D:\FireWatch
```

ห้ามเปิด อ่าน ค้นหา แก้ไข ลบ คัดลอก หรือย้ายไฟล์ในโฟลเดอร์ต่อไปนี้:

```text
D:\Projects\guts-ess
D:\GutsWebServer\ESS\Check-In
```

ข้อกำหนดด้านความปลอดภัย:

1. ห้ามใช้ฐานข้อมูลหรือตารางของ GUTS ESS
2. ห้ามใช้ไฟล์ `.env` ของ GUTS ESS
3. ห้ามสร้าง Foreign Key ไปยังฐานข้อมูลภายนอก
4. ห้ามแก้ไข Caddyfile, Cloudflare Tunnel, Windows Service หรือ Script ของ GUTS ESS
5. ห้ามใช้ชื่อ Windows Service ที่ขึ้นต้นด้วย `GUTSESS`
6. ห้ามค้นหาไฟล์แบบครอบคลุมทั้งไดรฟ์ `D:`
7. ห้ามใช้ Relative Path ที่ออกนอก `D:\FireWatch`
8. ห้ามรัน Migration หากฐานข้อมูลปลายทางไม่ใช่ `firewatch_db`
9. ห้ามใช้คำสั่ง `DROP DATABASE` หรือ `DROP TABLE` โดยไม่ได้รับอนุญาต
10. หาก Current Working Directory ไม่อยู่ภายใน `D:\FireWatch` ให้หยุดทำงานทันที

---

## 1. พื้นที่นำร่อง

* อำเภอเฉลิมพระเกียรติ
* จังหวัดน่าน
* ตำบลห้วยโก๋น
* ตำบลขุนน่าน

ระบบประมวลผลเฉพาะจุดความร้อนที่อยู่ภายในขอบเขต Polygon ของอำเภอเฉลิมพระเกียรติ จังหวัดน่าน

จุดความร้อนที่อยู่นอกพื้นที่ รวมถึงจุดที่อยู่ฝั่งประเทศลาว จะไม่ถูกนำมาสร้างเหตุการณ์ในระบบ

---

## 2. วัตถุประสงค์

1. ตรวจจับจุดความร้อนจากข้อมูลดาวเทียม
2. จำกัดการตรวจสอบเฉพาะพื้นที่ที่กำหนด
3. วิเคราะห์ว่าจุดความร้อนอยู่ในเขตประเภทใด
4. แยกไฟป่าออกจากแหล่งความร้อนทั่วไป
5. รวมจุดความร้อนใกล้กันเป็นเหตุการณ์เดียว
6. ประเมินระดับความเสี่ยงด้วย Rule Engine และ AI
7. แจ้งเตือนเจ้าหน้าที่โดยไม่ต้องรอการตรวจสอบเบื้องต้น
8. แสดงเหตุผลประกอบการวิเคราะห์ของ AI
9. เก็บผลการตรวจสอบจริงเพื่อปรับปรุงโมเดล
10. รองรับการขยายไปยังอำเภอหรือจังหวัดอื่นในอนาคต

---

## 3. เทคโนโลยีหลัก

### Frontend

* React
* TypeScript
* Vite
* Leaflet หรือ MapLibre
* React Leaflet
* CSS Modules
* Axios หรือ Fetch API

### Backend

* Python
* FastAPI
* Pydantic
* SQLAlchemy 2.0
* Alembic
* Shapely
* GeoJSON
* GeoPandas
* Scikit-learn
* APScheduler หรือ Background Worker

### Database

* MySQL 8
* UTF8MB4
* Database: `firewatch_db`
* Application user: `firewatch_app`

### Deployment

* Windows Server หรือ Windows 11
* Caddy
* Cloudflare Named Tunnel
* Windows Service
* GitHub
* PWA
* Capacitor สำหรับ Android

---

## 4. โครงสร้างโปรเจกต์

```text
FireWatch/
│
├── README.md
├── .env.example
├── .gitignore
├── docker-compose.yml
├── LICENSE
│
├── backend/
│   ├── requirements.txt
│   ├── alembic.ini
│   ├── run.py
│   │
│   ├── app/
│   │   ├── __init__.py
│   │   ├── main.py
│   │   │
│   │   ├── core/
│   │   │   ├── __init__.py
│   │   │   ├── config.py
│   │   │   ├── constants.py
│   │   │   ├── database.py
│   │   │   ├── error_messages.py
│   │   │   ├── logging_config.py
│   │   │   ├── security.py
│   │   │   └── timezone.py
│   │   │
│   │   ├── api/
│   │   │   ├── __init__.py
│   │   │   ├── router.py
│   │   │   │
│   │   │   └── endpoints/
│   │   │       ├── auth.py
│   │   │       ├── dashboard.py
│   │   │       ├── monitoring_area.py
│   │   │       ├── area_type.py
│   │   │       ├── monitoring_zone.py
│   │   │       ├── satellite_hotspot.py
│   │   │       ├── fire_event.py
│   │   │       ├── fire_verification.py
│   │   │       ├── fire_alert.py
│   │   │       ├── burn_permission.py
│   │   │       ├── weather.py
│   │   │       ├── ai_analysis.py
│   │   │       └── system_setting.py
│   │   │
│   │   ├── models/
│   │   │   ├── __init__.py
│   │   │   ├── monitoring_area.py
│   │   │   ├── area_type.py
│   │   │   ├── monitoring_zone.py
│   │   │   ├── satellite_hotspot.py
│   │   │   ├── fire_event.py
│   │   │   ├── fire_event_hotspot.py
│   │   │   ├── fire_verification.py
│   │   │   ├── fire_alert.py
│   │   │   ├── burn_permission.py
│   │   │   ├── permanent_heat_source.py
│   │   │   ├── weather_snapshot.py
│   │   │   ├── ai_analysis_result.py
│   │   │   ├── notification_recipient.py
│   │   │   └── system_setting.py
│   │   │
│   │   ├── schemas/
│   │   │   ├── __init__.py
│   │   │   ├── monitoring_area.py
│   │   │   ├── area_type.py
│   │   │   ├── monitoring_zone.py
│   │   │   ├── satellite_hotspot.py
│   │   │   ├── fire_event.py
│   │   │   ├── fire_verification.py
│   │   │   ├── fire_alert.py
│   │   │   ├── burn_permission.py
│   │   │   ├── permanent_heat_source.py
│   │   │   ├── ai_analysis.py
│   │   │   └── common.py
│   │   │
│   │   ├── repositories/
│   │   │   ├── monitoring_area_repository.py
│   │   │   ├── monitoring_zone_repository.py
│   │   │   ├── hotspot_repository.py
│   │   │   ├── fire_event_repository.py
│   │   │   ├── verification_repository.py
│   │   │   └── alert_repository.py
│   │   │
│   │   ├── services/
│   │   │   ├── satellite_service.py
│   │   │   ├── hotspot_import_service.py
│   │   │   ├── geometry_service.py
│   │   │   ├── zone_classification_service.py
│   │   │   ├── permanent_heat_source_service.py
│   │   │   ├── burn_permission_service.py
│   │   │   ├── hotspot_cluster_service.py
│   │   │   ├── weather_service.py
│   │   │   ├── risk_analysis_service.py
│   │   │   ├── fire_event_service.py
│   │   │   ├── verification_service.py
│   │   │   ├── alert_service.py
│   │   │   └── dashboard_service.py
│   │   │
│   │   ├── rules/
│   │   │   ├── risk_rule_engine.py
│   │   │   ├── forest_rules.py
│   │   │   ├── factory_rules.py
│   │   │   ├── agriculture_rules.py
│   │   │   ├── community_rules.py
│   │   │   └── alert_rules.py
│   │   │
│   │   ├── ai/
│   │   │   ├── __init__.py
│   │   │   ├── feature_builder.py
│   │   │   ├── model_loader.py
│   │   │   ├── fire_classifier.py
│   │   │   ├── confidence_calculator.py
│   │   │   ├── explanation_builder.py
│   │   │   ├── training_service.py
│   │   │   │
│   │   │   └── model_versions/
│   │   │       ├── README.md
│   │   │       └── .gitkeep
│   │   │
│   │   ├── integrations/
│   │   │   ├── nasa_firms_client.py
│   │   │   ├── gistda_client.py
│   │   │   ├── weather_client.py
│   │   │   ├── line_client.py
│   │   │   ├── email_client.py
│   │   │   └── sms_client.py
│   │   │
│   │   ├── workers/
│   │   │   ├── satellite_worker.py
│   │   │   ├── hotspot_analysis_worker.py
│   │   │   ├── notification_worker.py
│   │   │   ├── event_tracking_worker.py
│   │   │   └── worker_runner.py
│   │   │
│   │   ├── utils/
│   │   │   ├── datetime_utils.py
│   │   │   ├── geo_utils.py
│   │   │   ├── distance_utils.py
│   │   │   ├── json_utils.py
│   │   │   └── file_utils.py
│   │   │
│   │   └── seeders/
│   │       ├── seed_area_types.py
│   │       ├── seed_system_settings.py
│   │       └── seed_monitoring_area.py
│   │
│   ├── migrations/
│   │   └── versions/
│   │
│   └── tests/
│       ├── conftest.py
│       ├── test_geometry_service.py
│       ├── test_zone_classification.py
│       ├── test_hotspot_cluster.py
│       ├── test_risk_rule_engine.py
│       ├── test_fire_classifier.py
│       ├── test_alert_rules.py
│       └── test_fire_event_api.py
│
├── frontend/
│   ├── package.json
│   ├── package-lock.json
│   ├── tsconfig.json
│   ├── vite.config.ts
│   ├── index.html
│   │
│   └── src/
│       ├── main.tsx
│       ├── App.tsx
│       │
│       ├── assets/
│       │
│       ├── components/
│       │   ├── Header/
│       │   ├── FireMap/
│       │   ├── HotspotMarker/
│       │   ├── FireEventMarker/
│       │   ├── ZoneEditor/
│       │   ├── ZoneLegend/
│       │   ├── RiskBadge/
│       │   ├── AlertStatus/
│       │   ├── FireEventModal/
│       │   └── VerificationModal/
│       │
│       ├── pages/
│       │   ├── Login/
│       │   ├── Dashboard/
│       │   ├── MonitoringMap/
│       │   ├── MonitoringArea/
│       │   ├── ZoneManagement/
│       │   ├── HotspotHistory/
│       │   ├── FireEvents/
│       │   ├── Verification/
│       │   ├── BurnPermission/
│       │   ├── NotificationSettings/
│       │   └── SystemSettings/
│       │
│       ├── services/
│       │   ├── api.ts
│       │   ├── monitoringAreaApi.ts
│       │   ├── zoneApi.ts
│       │   ├── hotspotApi.ts
│       │   ├── fireEventApi.ts
│       │   ├── verificationApi.ts
│       │   └── settingApi.ts
│       │
│       ├── hooks/
│       │   ├── useFireEvents.ts
│       │   ├── useHotspots.ts
│       │   └── useMonitoringZones.ts
│       │
│       ├── types/
│       │   ├── monitoringArea.ts
│       │   ├── monitoringZone.ts
│       │   ├── satelliteHotspot.ts
│       │   ├── fireEvent.ts
│       │   └── aiAnalysis.ts
│       │
│       └── utils/
│           ├── dateTime.ts
│           ├── map.ts
│           └── risk.ts
│
├── mobile/
│   └── README.md
│
├── data/
│   ├── boundaries/
│   │   ├── chaloem_phra_kiat_nan.geojson
│   │   ├── huai_kon.geojson
│   │   └── khun_nan.geojson
│   │
│   ├── forests/
│   │   └── forest_boundaries.geojson
│   │
│   ├── protected_areas/
│   │   └── protected_areas.geojson
│   │
│   ├── samples/
│   │   ├── sample_hotspots.csv
│   │   └── sample_weather.json
│   │
│   └── training/
│       └── verified_fire_events.csv
│
├── scripts/
│   ├── import_district_boundary.py
│   ├── import_monitoring_zones.py
│   ├── import_hotspot_sample.py
│   ├── train_fire_model.py
│   ├── evaluate_fire_model.py
│   └── export_training_dataset.py
│
└── docs/
    ├── system-architecture.md
    ├── database-design.md
    ├── satellite-data.md
    ├── monitoring-zone-design.md
    ├── risk-scoring.md
    ├── ai-model.md
    ├── notification-flow.md
    ├── api-design.md
    ├── testing.md
    └── deployment.md
```

---

## 5. ภาพรวมการทำงาน

```text
ดาวเทียมตรวจพบจุดความร้อน
        ↓
Satellite Worker ดึงข้อมูล
        ↓
ตรวจพิกัดว่าอยู่ในอำเภอเฉลิมพระเกียรติหรือไม่
        ↓
ตรวจประเภทพื้นที่
        ↓
ตรวจแหล่งความร้อนประจำ
        ↓
ตรวจใบอนุญาตเผา
        ↓
รวมจุดความร้อนใกล้กันเป็นเหตุการณ์
        ↓
วิเคราะห์ด้วย Rule Engine
        ↓
วิเคราะห์ด้วย AI
        ↓
คำนวณระดับความเสี่ยง
        ↓
แจ้งเตือนตามระดับ
        ↓
ติดตามเหตุการณ์จนกว่าจะปิดเหตุ
```

---

## 6. ประเภทพื้นที่

ระบบต้องอนุญาตให้ผู้ดูแลเพิ่มประเภทพื้นที่ใหม่ได้ โดยไม่ต้องแก้โค้ดหลัก

ประเภทเริ่มต้น:

| รหัส               | ชื่อประเภท         |
| ------------------ | ------------------ |
| `forest`           | เขตป่า             |
| `protected_forest` | เขตป่าอนุรักษ์     |
| `agriculture`      | เขตเกษตร           |
| `factory`          | เขตโรงงาน          |
| `community`        | เขตชุมชน           |
| `waste_site`       | เขตบ่อขยะ          |
| `incinerator`      | เขตเตาเผา          |
| `registered_burn`  | เขตเผาที่ลงทะเบียน |
| `special_watch`    | เขตเฝ้าระวังพิเศษ  |
| `military`         | เขตทหาร            |
| `tourism`          | เขตท่องเที่ยว      |
| `other`            | เขตอื่น ๆ          |

ผู้ดูแลสามารถกำหนด:

* ชื่อประเภท
* สีบนแผนที่
* คะแนนความเสี่ยงเริ่มต้น
* วิธีแจ้งเตือน
* ต้องตรวจสอบซ้ำหรือไม่
* อนุญาตให้ AI แจ้งอัตโนมัติหรือไม่

---

## 7. รูปแบบพื้นที่บนแผนที่

ระบบรองรับพื้นที่ 3 รูปแบบ

### Point และ Radius

เหมาะสำหรับ:

* โรงงาน
* เตาเผา
* บ่อขยะ
* จุดก่อไฟประจำ
* จุดตรวจวัด

### Polygon

เหมาะสำหรับ:

* เขตป่า
* เขตเกษตร
* หมู่บ้าน
* พื้นที่อนุรักษ์
* พื้นที่เฝ้าระวัง

### Line และ Buffer

เหมาะสำหรับ:

* แนวชายแดน
* ถนน
* แนวกันไฟ
* แนวสายส่งไฟฟ้า

---

## 8. การวิเคราะห์จุดความร้อน

ระบบวิเคราะห์ข้อมูลต่อไปนี้:

* Latitude
* Longitude
* เวลาที่ตรวจพบ
* ดาวเทียม
* เซนเซอร์
* Confidence
* FRP
* Brightness
* กลางวันหรือกลางคืน
* จำนวนจุดใกล้เคียง
* จำนวนครั้งที่ตรวจพบซ้ำ
* ระยะเวลาที่ตรวจพบต่อเนื่อง
* ประเภทพื้นที่
* ระยะจากเขตป่า
* ระยะจากชุมชน
* ระยะจากโรงงาน
* ระยะจากแหล่งน้ำ
* ระยะจากแนวชายแดน
* ใบอนุญาตเผา
* ความเร็วลม
* ทิศทางลม
* ความชื้น
* ปริมาณฝน
* อุณหภูมิ
* ความลาดชัน
* ประวัติการเกิดไฟบริเวณเดิม

---

## 9. Rule Engine

Rule Engine ทำหน้าที่ประเมินความเสี่ยงตามกฎที่อธิบายได้

ตัวอย่างคะแนนเริ่มต้น:

```text
อยู่ในเขตป่า                         +30
อยู่ในเขตป่าอนุรักษ์                 +35
อยู่ใกล้ป่าไม่เกิน 1 กิโลเมตร       +20
พบหลายจุดใกล้กัน                     +20
ตรวจพบซ้ำ                            +20
ค่า FRP สูง                           +15
ไม่มีใบอนุญาตเผา                      +10
ลมพัดเข้าหาชุมชน                     +15
ไม่มีฝนต่อเนื่องหลายวัน               +10

อยู่ในโรงงานที่ลงทะเบียน              -25
อยู่ในเตาเผาที่ลงทะเบียน              -25
มีใบอนุญาตเผาที่ยังมีผล               -20
เป็นแหล่งความร้อนประจำ                -15
ตรวจพบเพียงจุดเดียวและ FRP ต่ำ         -10
```

คะแนนทั้งหมดต้องตั้งค่าได้จากฐานข้อมูลในอนาคต

---

## 10. ระดับความเสี่ยง

|  คะแนน | ระดับ     | การดำเนินการ                   |
| -----: | --------- | ------------------------------ |
|   0–29 | ต่ำ       | บันทึกข้อมูล                   |
|  30–49 | เฝ้าระวัง | แสดงบน Dashboard               |
|  50–69 | ปานกลาง   | แจ้งผู้ดูแลพื้นที่             |
|  70–84 | สูง       | แจ้งเจ้าหน้าที่ตรวจสอบเร่งด่วน |
| 85–100 | วิกฤต     | แจ้งทีมปฏิบัติการทันที         |

---

## 11. การวิเคราะห์ด้วย AI

AI ใช้ข้อมูลที่ผ่านการเตรียมจาก `feature_builder.py`

ตัวอย่าง Feature:

```text
frp
confidence_score
hotspot_count
repeat_count
event_duration_minutes
distance_to_forest_meter
distance_to_factory_meter
distance_to_community_meter
distance_to_previous_fire_meter
wind_speed
humidity
rainfall
temperature
slope
land_type
day_night
has_burn_permission
is_permanent_heat_source
```

ประเภทผลลัพธ์:

```text
wildfire
agricultural_burn
factory_heat
ordinary_fire
waste_burning
false_positive
unknown
```

ตัวอย่างผลวิเคราะห์:

```json
{
  "prediction": "wildfire",
  "confidence": 0.87,
  "risk_score": 88,
  "risk_level": "critical",
  "automatic_action": "urgent_dispatch",
  "reasons": [
    "จุดความร้อนอยู่ในเขตป่า",
    "ตรวจพบหลายจุดในพื้นที่ใกล้เคียง",
    "ไม่พบใบอนุญาตเผา",
    "ไม่อยู่ในแหล่งความร้อนประจำ",
    "ลมพัดเข้าหาพื้นที่ชุมชน"
  ]
}
```

AI ต้องส่งคืนเหตุผลประกอบทุกครั้ง ไม่ควรส่งเพียงผลลัพธ์ว่าเป็นไฟป่าหรือไม่เป็นไฟป่า

---

## 12. การรวมจุดความร้อนเป็นเหตุการณ์

จุดความร้อนหลายจุดที่อยู่ใกล้กันต้องถูกรวมเป็นเหตุการณ์เดียว

ตัวอย่างค่าเริ่มต้น:

```text
ระยะรวมกลุ่ม: 1,000 เมตร
ช่วงเวลารวมกลุ่ม: 2 ชั่วโมง
```

ตัวอย่าง:

```text
พบจุดความร้อน 5 จุด
อยู่ภายในระยะ 800 เมตร
ตรวจพบภายในเวลา 90 นาที

ผลลัพธ์:
สร้าง Fire Event จำนวน 1 เหตุการณ์
```

---

## 13. สถานะเหตุการณ์

```text
detected
ตรวจพบจากดาวเทียม

analyzing
กำลังวิเคราะห์

watching
กำลังเฝ้าระวัง

pending_check
รอการตรวจสอบพื้นที่

suspected_fire
สงสัยว่าเกิดเหตุไฟ

confirmed
ยืนยันว่าเกิดเหตุไฟ

rejected
ไม่ใช่เหตุไฟป่า

resolved
ควบคุมเหตุได้แล้ว

cancelled
ยกเลิกเหตุการณ์
```

---

## 14. การแจ้งเตือนอัตโนมัติ

### ระดับต่ำ

* บันทึกข้อมูล
* ไม่ส่งข้อความ

### ระดับเฝ้าระวัง

* แสดงบน Dashboard
* ติดตามในรอบดาวเทียมถัดไป

### ระดับปานกลาง

* แจ้งผู้ดูแลระบบ
* แจ้งผู้รับผิดชอบพื้นที่

### ระดับสูง

* แจ้งเจ้าหน้าที่ตรวจสอบทันที
* ส่งพิกัด
* ส่งประเภทพื้นที่
* ส่งคะแนนความเสี่ยง
* ส่งเหตุผลประกอบ

### ระดับวิกฤต

* แจ้งทีมดับไฟ
* แจ้งศูนย์ควบคุม
* แจ้งผู้บริหารที่รับผิดชอบ
* ติดตามเหตุการณ์ต่อเนื่อง

ข้อความแจ้งเตือนต้องระบุว่าเป็นผลการวิเคราะห์จาก AI และยังไม่ได้รับการยืนยัน เว้นแต่มีหลักฐานยืนยันแล้ว

ตัวอย่าง:

```text
แจ้งเตือนจุดความร้อนความเสี่ยงสูง

พื้นที่: เขตป่า ตำบลขุนน่าน
อำเภอเฉลิมพระเกียรติ จังหวัดน่าน

คะแนนความเสี่ยง: 82
ระดับ: สูง
AI ประเมินว่าอาจเป็นไฟป่า: 84%

เหตุผล:
- ตรวจพบ 4 จุดภายในรัศมี 900 เมตร
- จุดอยู่ในเขตป่า
- ไม่พบใบอนุญาตเผา
- ลมพัดเข้าหาพื้นที่ชุมชน

สถานะ:
ยังไม่ได้รับการยืนยันจากเจ้าหน้าที่
```

---

## 15. ตารางฐานข้อมูลหลัก

### `monitoring_area`

เก็บพื้นที่หลักที่ระบบต้องตรวจสอบ

```text
monitoring_area_id
area_code
area_name
province_name
district_name
boundary_geojson
buffer_meter
is_active
created_at
updated_at
```

### `area_type`

เก็บประเภทพื้นที่

```text
area_type_id
type_code
type_name
description
map_color
default_risk_score
default_alert_action
is_active
created_at
updated_at
```

### `monitoring_zone`

เก็บพื้นที่ที่ผู้ดูแลวาดบนแผนที่

```text
zone_id
monitoring_area_id
area_type_id
zone_name
geometry_type
geometry_geojson
center_latitude
center_longitude
radius_meter
risk_score_adjustment
alert_action
is_active
created_at
updated_at
```

### `permanent_heat_source`

เก็บแหล่งความร้อนประจำ

```text
source_id
zone_id
source_name
source_type
latitude
longitude
radius_meter
normal_start_time
normal_end_time
normal_frp_min
normal_frp_max
is_active
created_at
updated_at
```

### `satellite_hotspot`

เก็บข้อมูลจุดความร้อนดิบ

```text
hotspot_id
external_hotspot_key
source_name
satellite
sensor
latitude
longitude
detected_at
confidence
brightness
frp
day_night
raw_data
created_at
```

### `fire_event`

เก็บเหตุการณ์ที่ผ่านการรวมกลุ่มแล้ว

```text
event_id
monitoring_area_id
first_detected_at
last_detected_at
center_latitude
center_longitude
hotspot_count
area_type_id
rule_score
ai_score
final_risk_score
risk_level
ai_prediction
ai_confidence
event_status
created_at
updated_at
```

### `fire_event_hotspot`

เชื่อมจุดความร้อนกับเหตุการณ์

```text
event_hotspot_id
event_id
hotspot_id
created_at
```

### `fire_verification`

เก็บผลการตรวจสอบภาคสนาม

```text
verification_id
event_id
verification_result
verified_by
verified_at
latitude
longitude
photo_path
note
created_at
```

### `burn_permission`

เก็บข้อมูลการอนุญาตเผา

```text
permission_id
zone_id
permission_type
start_datetime
end_datetime
responsible_name
contact_phone
approval_reference
permission_status
created_at
updated_at
```

### `ai_analysis_result`

เก็บผลวิเคราะห์จาก AI

```text
analysis_id
event_id
model_name
model_version
prediction
confidence
risk_score
features_json
reasons_json
analyzed_at
```

### `fire_alert`

เก็บประวัติการส่งแจ้งเตือน

```text
alert_id
event_id
alert_level
alert_channel
recipient
message
sent_at
delivery_status
error_message
```

---

## 16. API เบื้องต้น

### Monitoring Area

```http
GET    /api/monitoring-areas
POST   /api/monitoring-areas
GET    /api/monitoring-areas/{area_id}
PUT    /api/monitoring-areas/{area_id}
DELETE /api/monitoring-areas/{area_id}
```

### Area Type

```http
GET    /api/area-types
POST   /api/area-types
PUT    /api/area-types/{area_type_id}
DELETE /api/area-types/{area_type_id}
```

### Monitoring Zone

```http
GET    /api/monitoring-zones
POST   /api/monitoring-zones
GET    /api/monitoring-zones/{zone_id}
PUT    /api/monitoring-zones/{zone_id}
DELETE /api/monitoring-zones/{zone_id}
```

### Satellite Hotspot

```http
GET  /api/satellite-hotspots
GET  /api/satellite-hotspots/latest
POST /api/satellite-hotspots/import
```

### Fire Event

```http
GET  /api/fire-events
GET  /api/fire-events/{event_id}
POST /api/fire-events/{event_id}/analyze
POST /api/fire-events/{event_id}/close
```

### Verification

```http
POST /api/fire-events/{event_id}/verify
GET  /api/fire-events/{event_id}/verifications
```

### Alert

```http
POST /api/fire-events/{event_id}/alerts
GET  /api/fire-events/{event_id}/alerts
```

### Dashboard

```http
GET /api/dashboard/summary
GET /api/dashboard/risk-statistics
GET /api/dashboard/latest-events
```

---

## 17. การสร้างฐานข้อมูล FireWatch

สร้างฐานข้อมูลใหม่โดยแยกจาก GUTS ESS:

```sql
CREATE DATABASE firewatch_db
CHARACTER SET utf8mb4
COLLATE utf8mb4_unicode_ci;
```

สร้างผู้ใช้สำหรับ FireWatch เท่านั้น:

```sql
CREATE USER 'firewatch_app'@'localhost'
IDENTIFIED BY 'CHANGE_THIS_PASSWORD';

GRANT SELECT, INSERT, UPDATE, DELETE, CREATE, ALTER, INDEX
ON firewatch_db.*
TO 'firewatch_app'@'localhost';

FLUSH PRIVILEGES;
```

ห้ามใช้ `root` เป็นผู้ใช้ของ Application ในระบบจริง ก่อนรัน Alembic หรือเริ่ม Backend ต้องตรวจสอบว่า `DATABASE_URL` ชี้ไปที่ `firewatch_db` เท่านั้น

---

## 18. Environment Variables

สร้างไฟล์ `.env` จาก `.env.example`

```env
APP_NAME=FireWatch
APP_ENV=development
APP_DEBUG=true
APP_TIMEZONE=Asia/Bangkok

API_PREFIX=/api

DATABASE_NAME=firewatch_db
DATABASE_URL=mysql+pymysql://firewatch_app:CHANGE_THIS_PASSWORD@127.0.0.1:3306/firewatch_db

FRONTEND_ORIGIN=http://localhost:5174
FRONTEND_URL=http://localhost:5174

MONITORING_PROVINCE=น่าน
MONITORING_DISTRICT=เฉลิมพระเกียรติ

SATELLITE_PROVIDER=NASA_FIRMS
SATELLITE_API_URL=
SATELLITE_API_KEY=

HOTSPOT_FETCH_INTERVAL_MINUTES=30
HOTSPOT_CLUSTER_RADIUS_METER=1000
HOTSPOT_CLUSTER_TIME_MINUTES=120

WEATHER_API_URL=
WEATHER_API_KEY=

AI_MODEL_PATH=app/ai/model_versions/fire_classifier.joblib
AI_AUTO_ANALYSIS=true
AI_MINIMUM_CONFIDENCE=0.70

AUTO_NOTIFY_HIGH_RISK=true
AUTO_NOTIFY_CRITICAL_RISK=true

LINE_CHANNEL_ACCESS_TOKEN=
LINE_CHANNEL_SECRET=

SMTP_HOST=
SMTP_PORT=587
SMTP_USERNAME=
SMTP_PASSWORD=
SMTP_FROM_EMAIL=
```

ห้ามนำไฟล์ `.env` จริงขึ้น GitHub

---

## 19. การติดตั้ง Backend

```bash
cd backend

python -m venv venv
```

### Windows PowerShell

```powershell
.\venv\Scripts\Activate.ps1
```

### Windows Command Prompt

```cmd
venv\Scripts\activate
```

ติดตั้ง Package:

```bash
pip install -r requirements.txt
```

สร้างฐานข้อมูลและ Migration:

```bash
alembic upgrade head
```

รัน Backend:

```bash
uvicorn app.main:app --host 127.0.0.1 --port 10010 --reload
```

เปิด API Documentation:

```text
http://127.0.0.1:10010/docs
```

---

## 20. การติดตั้ง Frontend

```bash
cd frontend
npm install
npm run dev
```

เปิดเว็บไซต์:

```text
http://localhost:5174
```

สร้าง Production Build:

```bash
npm run build
```

---

## 21. การรัน Worker

Worker ใช้ดึงข้อมูลดาวเทียม วิเคราะห์เหตุการณ์ และส่งแจ้งเตือน

```bash
cd backend
python -m app.workers.worker_runner
```

Worker หลัก:

```text
satellite_worker
ดึงข้อมูลจุดความร้อน

hotspot_analysis_worker
จัดประเภทพื้นที่ รวมกลุ่ม และวิเคราะห์ความเสี่ยง

notification_worker
ส่งแจ้งเตือน

event_tracking_worker
ติดตามเหตุการณ์ที่ยังไม่ปิด
```

---

## 22. การนำเข้าขอบเขตอำเภอ

วางไฟล์ GeoJSON ที่:

```text
data/boundaries/chaloem_phra_kiat_nan.geojson
```

นำเข้า:

```bash
python scripts/import_district_boundary.py \
    --monitoring-area-id 1 \
    --geojson data/boundaries/chaloem_phra_kiat_nan.geojson \
    --source chaloem_phra_kiat_nan_district_boundary_v1 \
    --source-crs EPSG:4326
```

ระบบต้องตรวจสอบว่า GeoJSON มี Coordinate Reference System ที่รองรับ และพิกัดอยู่ในรูปแบบ Longitude, Latitude

**ข้อกำหนด (Phase 2.6 -- District Boundary Import and Polygon Containment):**

- `--source-crs` ต้องเป็น `EPSG:4326` เท่านั้น -- ไม่มีการแปลงพิกัดในเฟสนี้
- รับเฉพาะ Polygon, MultiPolygon, Feature ที่ครอบ Polygon/MultiPolygon หนึ่งรูป หรือ
  FeatureCollection ที่มี Feature ขอบเขตที่ใช้ได้เพียงหนึ่งรายการ
- Geometry ที่ไม่ถูกต้อง (self-intersecting, พิกัด NaN/Infinity, ลองจิจูด/ละติจูดนอกช่วง,
  CRS ที่ไม่ใช่ EPSG:4326) จะถูกปฏิเสธเสมอ -- ระบบจะไม่พยายามซ่อมแซม geometry ให้อัตโนมัติ
- ไฟล์ GeoJSON ต้องอยู่ภายใน `data/boundaries` เท่านั้น (ไม่รับ path traversal หรือ symlink
  ที่ชี้ออกนอกโฟลเดอร์นี้), เป็นไฟล์ `.geojson`/`.json`, ขนาดไม่เกินขีดจำกัดที่กำหนด
- เมื่อนำเข้าสำเร็จ ระบบจะเก็บ `boundary_geojson` (canonical GeoJSON), `boundary_source`,
  และ `boundary_version` (SHA-256 hex digest 64 ตัวอักษรของ geometry ที่ผ่านการทำ canonicalize)
  ลงใน `monitoring_area` แถวที่ระบุ พร้อมบันทึก audit row
  `monitoring_area.boundary.imported` ในธุรกรรมเดียวกัน
- การตรวจสอบจุดอยู่ในขอบเขต (point-in-polygon) ใช้ `geometry.covers(Point(longitude, latitude))`
  ผ่าน Shapely/GEOS เท่านั้น -- ไม่ใช้ MySQL Spatial column หรือ `ST_Contains`/`ST_Within`
- ฟีเจอร์นี้เป็นเครื่องมือ CLI สำหรับผู้ดูแลระบบเท่านั้น -- API จัดการพื้นที่ตรวจสอบ (Phase 2.5)
  ยังไม่รองรับการเขียนข้อมูลขอบเขตผ่าน HTTP

---

## 23. การเพิ่มเขตบนแผนที่

ผู้ดูแลสามารถ:

1. เปิดหน้า Zone Management
2. เลือกพื้นที่อำเภอเฉลิมพระเกียรติ
3. เลือกประเภทพื้นที่
4. วาด Point, Circle, Polygon หรือ Line
5. กำหนดชื่อพื้นที่
6. กำหนดคะแนนความเสี่ยง
7. กำหนดกฎการแจ้งเตือน
8. บันทึกพื้นที่

ตัวอย่าง:

```text
ชื่อเขต: พื้นที่ป่าขุนน่าน
ประเภท: เขตป่า
รูปแบบ: Polygon
คะแนนเพิ่ม: 30
แจ้งอัตโนมัติเมื่อความเสี่ยงสูง: ใช่
```

**ข้อกำหนด (Phase 2.7A -- Monitoring Zone Management and Classification, backend primitives only -- ยังไม่มี HTTP endpoint):**

- รูปแบบที่รองรับในเฟสนี้มีเพียง 3 แบบ: `polygon` (Polygon/MultiPolygon), `circle`
  (จุดศูนย์กลาง + `radius_meter` มากกว่า 0), และ `line` (LineString/MultiLineString +
  `buffer_meter` มากกว่า 0) -- รูปแบบ `Point` เดี่ยว ๆ ถูกเลื่อนไปเป็น Phase 2.9 และ
  จะถูกปฏิเสธหากส่งมาในเฟสนี้
- พิกัดต้องเป็น EPSG:4326 เท่านั้น ในรูปแบบ Longitude, Latitude เสมอ (เช่นเดียวกับ Phase 2.6)
- การตรวจสอบจุดอยู่ในเขตใช้ `covers()` เหมือน Phase 2.6 -- ขอบเขตนอกของ Polygon,
  ขอบวงกลม, และขอบของแนวกันชนเส้นทาง ถือว่าอยู่ภายในเขต
- ระยะ `radius_meter`/`buffer_meter` แปลงจากเมตรเป็นองศาด้วยวิธี equirectangular
  แบบท้องถิ่น (local equirectangular approximation) ซึ่งเหมาะสำหรับพื้นที่ระดับอำเภอ
  เท่านั้น -- ไม่ใช้ไลบรารีแปลงพิกัดเพิ่มเติม (ไม่มี PyProj/GeoPandas/GDAL)
- แต่ละเขตมีค่า `priority` (ค่าเริ่มต้น 0) -- หากจุดหนึ่งอยู่ในหลายเขตที่ยัง active
  พร้อมกัน เขตที่มี priority สูงสุดจะชนะ และค่า `risk_score_adjustment` จะไม่ถูกรวมกัน
  หากมีหลายเขตที่ priority สูงสุดเท่ากัน ระบบจะไม่เลือกเขตใดเขตหนึ่งเองแต่จะรายงาน
  ข้อผิดพลาดแทน
- `risk_score_adjustment` เป็นค่าปรับ (ไม่ใช่คะแนนสัมบูรณ์แบบ `area_type`) อยู่ในช่วง
  -100 ถึง 100 และสามารถเป็นค่าลบได้ (เช่น เขตแนวกันไฟที่ลดความเสี่ยง)
- ระบบยังไม่คำนวณคะแนนความเสี่ยงสุดท้าย -- ส่งคืนเพียง area_type และ
  risk_score_adjustment ที่ตั้งค่าไว้เท่านั้น

---

## 24. การฝึกโมเดล AI

ข้อมูลที่ใช้ฝึกโมเดลต้องมาจากเหตุการณ์ที่มีผลยืนยันแล้ว

ส่งออกข้อมูล:

```bash
python scripts/export_training_dataset.py
```

ฝึกโมเดล:

```bash
python scripts/train_fire_model.py
```

ประเมินโมเดล:

```bash
python scripts/evaluate_fire_model.py
```

ไฟล์โมเดลจะถูกบันทึกไว้ที่:

```text
backend/app/ai/model_versions/
```

ทุกโมเดลต้องมี:

* ชื่อโมเดล
* Version
* วันที่ฝึก
* จำนวนข้อมูล
* Accuracy
* Precision
* Recall
* F1 Score
* Confusion Matrix

---

## 25. การทดสอบ

รัน Test:

```bash
cd backend
pytest
```

กรณีสำคัญที่ต้องทดสอบ:

```text
จุดอยู่ภายในอำเภอ → รับเข้าระบบ
จุดอยู่นอกอำเภอ → ไม่รับเข้าระบบ
จุดอยู่ฝั่งลาว → ไม่สร้างเหตุในอำเภอ
จุดอยู่ในเขตป่า → เพิ่มคะแนน
จุดอยู่ในโรงงาน → ตรวจรูปแบบความร้อนประจำ
จุดมีใบอนุญาตเผา → ลดระดับแจ้งเตือน
จุดตรวจพบซ้ำ → เพิ่มระดับความเสี่ยง
จุดหลายจุดใกล้กัน → รวมเป็นเหตุการณ์เดียว
AI คะแนนต่ำ → ไม่แจ้งระดับฉุกเฉิน
AI คะแนนสูงและ Rule Score สูง → แจ้งเร่งด่วน
```

---

## 26. หลักการด้านความปลอดภัย

1. ไม่ควรใช้ AI เป็นหลักฐานเพียงอย่างเดียวในการสั่งอพยพ
2. AI สามารถส่งสัญญาณเตือนและแจ้งหน่วยปฏิบัติการได้
3. ข้อความต้องระบุว่าเป็นผลการวิเคราะห์อัตโนมัติ
4. ต้องเก็บเหตุผลและ Feature ที่ใช้วิเคราะห์
5. ต้องบันทึก Model Version ทุกครั้ง
6. ต้องสามารถย้อนดูเหตุผลย้อนหลังได้
7. ต้องมีปุ่มยกเลิกหรือแก้ไขผลวิเคราะห์
8. ต้องไม่ตัดเขตโรงงานหรือกองไฟทั่วไปออกถาวร
9. ต้องติดตามว่าความร้อนขยายออกจากเขตเดิมหรือไม่
10. การแจ้งประชาชนวงกว้างต้องใช้เกณฑ์ที่เข้มกว่าการแจ้งเจ้าหน้าที่

---

## 27. ข้อจำกัดของระบบ

* ดาวเทียมอาจไม่เห็นไฟขนาดเล็ก
* เมฆ ควัน หรือเรือนยอดไม้อาจบดบังจุดความร้อน
* จุดจากดาวเทียมไม่ใช่ตำแหน่งเปลวไฟที่แม่นยำระดับเมตร
* ดาวเทียมไม่ได้ผ่านพื้นที่ตลอดเวลา
* โรงงาน เตาเผา และกิจกรรมบางประเภทอาจถูกตรวจเป็นจุดความร้อน
* AI อาจวิเคราะห์ผิดได้
* ระบบต้องใช้ข้อมูลจากเจ้าหน้าที่และข้อมูลภาคพื้นดินเพื่อปรับปรุงความแม่นยำ
* ระบบต้องมีช่องทางสำรองเมื่ออินเทอร์เน็ตหรือบริการภายนอกขัดข้อง

---

## 28. PWA และ Android Application

เมื่อ Frontend ผ่านการตรวจสอบและ Production Build สำเร็จแล้ว ให้เพิ่ม PWA และใช้ Capacitor สร้าง Android Application จาก Frontend เดิม

ค่าหลัก:

```text
App Name: FireWatch
App ID: com.firewatch.app
Web directory: dist
```

ลำดับการทำงาน:

1. เพิ่ม Web App Manifest และ App Icon
2. เพิ่ม Service Worker และรองรับการติดตั้งแบบ PWA
3. ติดตั้ง Capacitor
4. เพิ่ม Android Platform
5. Build Frontend และ Sync ไฟล์ไปยัง Android
6. ทดสอบการเรียก Backend API จาก Android
7. สร้าง Debug APK
8. เตรียมขั้นตอนสร้าง AAB ใน `docs/android-build.md`

ห้ามเริ่มสร้าง Android ก่อนคำสั่งต่อไปนี้ผ่านทั้งหมด:

```bash
npm run lint
npm run typecheck
npm run test
npm run build
```

---

## 29. Roadmap

### Phase 1: Monitoring Area

* นำเข้าขอบเขตอำเภอ
* แสดงแผนที่
* วาดและจัดการประเภทพื้นที่
* รองรับเขตป่า โรงงาน เกษตร ชุมชน และเขตอื่น ๆ

### Phase 2: Satellite Hotspot

* เชื่อมข้อมูลจุดความร้อน
* กรองเฉพาะอำเภอ
* แสดงจุดบนแผนที่
* เก็บประวัติ

### Phase 3: Rule Engine

* จัดประเภทพื้นที่
* ตรวจแหล่งความร้อนประจำ
* ตรวจใบอนุญาตเผา
* รวมจุดเป็นเหตุการณ์
* คำนวณความเสี่ยง

### Phase 4: Early Warning

* แจ้งผู้ดูแล
* แจ้งเจ้าหน้าที่พื้นที่
* แจ้งทีมปฏิบัติการ
* ติดตามสถานะเหตุการณ์

### Phase 5: AI Model

* เก็บข้อมูลผลยืนยัน
* สร้าง Training Dataset
* ฝึกโมเดล
* แสดง Probability และเหตุผล
* เปรียบเทียบ AI กับ Rule Engine

### Phase 6: Additional Sensors

* กล้องตรวจจับควัน
* กล้องแนวป่า
* เซนเซอร์ PM2.5
* เซนเซอร์อุณหภูมิ
* โดรน
* รายงานจากประชาชน

### Phase 7: Area Expansion

* เพิ่มอำเภออื่น
* เพิ่มจังหวัดอื่น
* เพิ่มศูนย์ควบคุมหลายพื้นที่
* กำหนดเจ้าหน้าที่รับผิดชอบตามเขต

---

## 30. เอกสารเพิ่มเติม

```text
docs/system-architecture.md
อธิบายภาพรวมระบบ

docs/database-design.md
อธิบายตารางและความสัมพันธ์

docs/satellite-data.md
อธิบายข้อมูลดาวเทียม

docs/monitoring-zone-design.md
อธิบายประเภทพื้นที่และการวาดเขต

docs/risk-scoring.md
อธิบายกฎคะแนนความเสี่ยง

docs/ai-model.md
อธิบาย Feature โมเดล และการฝึก AI

docs/notification-flow.md
อธิบายระดับและช่องทางแจ้งเตือน

docs/api-design.md
อธิบาย API

docs/testing.md
อธิบาย Test Case

docs/deployment.md
อธิบายการติดตั้งระบบจริง
```

---

## 31. หลักการสำหรับ AI ที่ช่วยเขียนโค้ด

AI ที่พัฒนาโปรเจกต์นี้ต้องปฏิบัติตามข้อกำหนดต่อไปนี้:

1. ใช้ FastAPI, Pydantic และ SQLAlchemy 2.0
2. ใช้ `select()` แทน `db.query()`
3. แยก Router, Schema, Model, Repository และ Service
4. Business Logic อยู่ใน Service
5. Rule Engine ต้องแยกจาก AI Model
6. ห้าม Hardcode ประเภทพื้นที่ไว้ใน Frontend
7. ประเภทพื้นที่ต้องเพิ่มจากฐานข้อมูลได้
8. จุดความร้อนทุกจุดต้องตรวจขอบเขตอำเภอก่อน
9. AI ต้องแสดงเหตุผลประกอบ
10. ต้องเก็บ Model Version
11. การแจ้งเตือนทุกครั้งต้องบันทึกประวัติ
12. ต้องเขียน Test สำหรับ Geometry และ Risk Rule
13. ต้องไม่แจ้งว่าเป็นไฟป่าโดยอาศัยจุดความร้อนเพียงจุดเดียว
14. ต้องไม่ยกเว้นโรงงานหรือแหล่งความร้อนถาวรแบบถาวร
15. ต้องรองรับการเพิ่มพื้นที่ตรวจสอบในอนาคต
16. ห้ามบันทึก API Key หรือ Password ลงใน Source Code
17. ต้องใช้ `.env` และ `.env.example`
18. ต้องบันทึกเวลาเป็น Timezone ที่ชัดเจน
19. API ต้องมี Validation และ Error Message ที่สม่ำเสมอ
20. การแก้ไขโค้ดต้องไม่เปลี่ยนส่วนอื่นที่ไม่ได้เกี่ยวข้อง
21. ต้องทำงานเฉพาะภายใน `D:\FireWatch`
22. ห้ามเปิด อ่าน ค้นหา หรือแก้ไขไฟล์ของ GUTS ESS
23. ก่อน Migration ต้องยืนยันชื่อฐานข้อมูลเป็น `firewatch_db`
24. หากตรวจพบ Path หรือ Database ที่ไม่ตรงข้อกำหนด ให้หยุดทำงานทันที

---

## 32. License

กำหนด License ตามการใช้งานของโครงการและข้อกำหนดของหน่วยงานเจ้าของระบบ
