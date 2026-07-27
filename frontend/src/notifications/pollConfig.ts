/** Alert-polling interval configuration (Phase 4B section 6). */

export const DEFAULT_POLL_INTERVAL_MS = 30_000;
export const MINIMUM_POLL_INTERVAL_MS = 15_000;

/** Parses/validates VITE_ALERT_POLL_INTERVAL_MS: an unset, blank, or
 * non-positive/non-finite value falls back to the 30s default; any
 * valid value below the 15s safety floor is clamped up to it. */
export function resolvePollIntervalMs(rawValue: string | undefined): number {
  if (rawValue === undefined || rawValue.trim() === "") {
    return DEFAULT_POLL_INTERVAL_MS;
  }
  const parsed = Number(rawValue);
  if (!Number.isFinite(parsed) || parsed <= 0) {
    return DEFAULT_POLL_INTERVAL_MS;
  }
  return Math.max(parsed, MINIMUM_POLL_INTERVAL_MS);
}

export const ALERT_POLL_INTERVAL_MS = resolvePollIntervalMs(
  import.meta.env.VITE_ALERT_POLL_INTERVAL_MS as string | undefined,
);
