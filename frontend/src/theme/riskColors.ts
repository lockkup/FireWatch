import type { RiskLevel, ZoneLayerId } from "../mocks/mockDashboardData";

/**
 * Centralized risk-level and monitoring-zone color roles for FireWatch.
 * Single source of truth for the hex values consumed by TS/TSX code (map
 * markers, zone-layer toggles, legends) — see DESIGN.md §7.4 and §14.3,
 * which both require one shared color mapping instead of independently
 * repeated hex values. CSS Modules use the matching semantic tokens
 * defined in `index.css` (`--danger`, `--warning`, `--info`, `--success`,
 * `--neutral`, ...).
 */
export const RISK_COLORS: Record<RiskLevel, string> = {
  critical: "#d83a3a",
  high: "#e59a18",
  medium: "#2474d8",
  low: "#2c9a62",
  watch: "#7b8782",
};

export const ZONE_LAYER_COLORS: Record<ZoneLayerId, string> = {
  forest: "#2d8a57",
  factory: "#7b7d85",
  community: "#2e7dd7",
  watch: "#8a63d2",
};
