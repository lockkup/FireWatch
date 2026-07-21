## ขอบเขตโฟลเดอร์โปรเจกต์

โปรเจกต์ FireWatch ต้องทำงานเฉพาะภายในโฟลเดอร์:

```text
D:\FireWatch
```

ก่อนสร้าง อ่าน แก้ไข ลบ คัดลอก หรือย้ายไฟล์ทุกครั้ง ต้องตรวจสอบว่า Current Working Directory อยู่ภายใน:

```text
D:\FireWatch
```

ห้าม Claude Code เปิด อ่าน ค้นหา แก้ไข คัดลอก ลบ หรือย้ายไฟล์ที่อยู่นอก `D:\FireWatch`

ห้ามเข้าไปทำงานในโฟลเดอร์ GUTS ESS ต่อไปนี้โดยเด็ดขาด:

```text
D:\Projects\guts-ess
D:\GutsWebServer\ESS\Check-In
```

ห้ามใช้คำสั่งค้นหาไฟล์แบบครอบคลุมทั้งไดรฟ์ `D:` เช่น:

```text
Get-ChildItem D:\ -Recurse
dir D:\ /s
ค้นหาไฟล์จาก D:\
```

ห้ามอ้างอิงไฟล์ผ่าน Relative Path ที่ออกนอกโปรเจกต์ เช่น:

```text
..
..\guts-ess
..\Projects
..\GutsWebServer
```

หาก Current Working Directory ไม่ได้อยู่ใน `D:\FireWatch` ให้หยุดทำงานทันทีและรายงานผู้ใช้ ห้ามเปลี่ยน Directory ไปยังตำแหน่งอื่นเอง

โครงสร้างระบบต้องเป็น:

```text
FireWatch:
D:\FireWatch

GUTS ESS Development:
D:\Projects\guts-ess

GUTS ESS Deployment:
D:\GutsWebServer\ESS\Check-In
```

ทั้งสามระบบต้องแยกไฟล์ การตั้งค่า Environment ฐานข้อมูล Migration Service Port และ Deployment ออกจากกันทั้งหมด
