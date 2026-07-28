/**
 * Presentation-only helpers shared by the Operations Map page and its
 * map/legend/event-list components (Phase 4E). Every value here is
 * derived from already-committed, already-approved facts -- no risk
 * score or risk level is ever computed here, only labeled/colored for
 * display. risk_level's five stored bands mirror
 * backend/app/rules/risk_rule_engine.py's RiskBand definitions exactly
 * (low/watch/medium/high/critical); alert severity/status labels are
 * reused unchanged from ../../pages/Alerts/fireAlertPresentation.ts
 * rather than redefined here.
 */
import type { OperationalMapEvent } from "../../api/operationalMap";

export const RISK_LEVEL_ORDER = ["low", "watch", "medium", "high", "critical"] as const;

export const RISK_LEVEL_LABELS_TH: Record<string, string> = {
  low: "ต่ำ",
  watch: "เฝ้าระวัง",
  medium: "ปานกลาง",
  high: "สูง",
  critical: "วิกฤต",
};

export const RISK_LEVEL_FILTER_OPTIONS: Array<{ value: string; label: string }> = [
  { value: "", label: "ทุกระดับความเสี่ยง" },
  ...RISK_LEVEL_ORDER.map((level) => ({ value: level, label: RISK_LEVEL_LABELS_TH[level] })),
];

/** Solid hex values matching this app's existing design tokens (see
 * src/index.css --danger/--warning/--info/--success/--neutral) --
 * spelled out as literal hex here (rather than `var(--x)`) because
 * these values feed Leaflet path styling, which does not reliably
 * resolve CSS custom properties. */
export const RISK_LEVEL_COLORS: Record<string, string> = {
  low: "#2c9a62",
  watch: "#7b8782",
  medium: "#2474d8",
  high: "#e59a18",
  critical: "#d83a3a",
};

export function riskLevelLabel(riskLevel: string): string {
  return RISK_LEVEL_LABELS_TH[riskLevel] ?? riskLevel;
}

export function riskLevelColor(riskLevel: string): string {
  return RISK_LEVEL_COLORS[riskLevel] ?? RISK_LEVEL_COLORS.low;
}

/** Clear emphasis for a high/critical *alert* -- distinct from
 * risk_level (an event can be risk_level "high"/"critical" yet still
 * have no fire_alert at all, or vice versa is impossible since alerts
 * are only ever generated from high/critical evaluations -- see
 * app/services/alert_eligibility_policy.py). Emphasis is driven by the
 * alert's own severity, never re-derived from risk_level. */
export function hasHighEmphasisAlert(event: OperationalMapEvent): boolean {
  return event.alert_severity === "high" || event.alert_severity === "critical";
}

export function eventKey(event: OperationalMapEvent): number {
  return event.risk_evaluation_id;
}
