/**
 * Thai labels for the documented reason_codes vocabulary a "scored"
 * hotspot_risk_evaluation can produce (backend/app/rules/
 * risk_rule_engine.py) -- the only evaluation status that ever produces
 * a fire_alert. An unknown/future code is displayed as-is rather than
 * guessing its meaning (Phase 4A section 6 requirement).
 */
const REASON_CODE_LABELS_TH: Record<string, string> = {
  base_area_type_score_applied: "ใช้คะแนนพื้นฐานตามประเภทพื้นที่",
  monitoring_zone_adjustment_applied: "ปรับคะแนนตามเขตพื้นที่เฝ้าระวัง",
  confirmed_normal_source_adjustment_applied: "ปรับคะแนนจากแหล่งความร้อนปกติที่ยืนยันแล้ว",
  valid_burn_permission_adjustment_applied: "ปรับคะแนนจากใบอนุญาตเผาที่ยังมีผลใช้ได้",
  score_clamped_to_minimum: "ปรับคะแนนให้อยู่ในช่วงต่ำสุดที่กำหนดไว้",
  score_clamped_to_maximum: "ปรับคะแนนให้อยู่ในช่วงสูงสุดที่กำหนดไว้",
};

export function getReasonCodeLabel(code: string): string {
  return REASON_CODE_LABELS_TH[code] ?? code;
}
