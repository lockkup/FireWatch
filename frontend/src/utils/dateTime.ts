/**
 * Asia/Bangkok time handling (Phase 4A). The backend stores and returns
 * naive UTC datetimes (no timezone suffix, e.g. "2026-07-27T08:00:00" --
 * see backend/app/core/security.py now_naive_utc() and every fire_alert
 * timestamp column). No date library is added; only the platform `Date`
 * and `Intl` APIs are used.
 */

const BANGKOK_TIME_ZONE = "Asia/Bangkok";
const BANGKOK_OFFSET_MINUTES = 7 * 60;
const NAIVE_ISO_PATTERN = /^(\d{4})-(\d{2})-(\d{2})T(\d{2}):(\d{2})(?::(\d{2}))?$/;
const HAS_TIMEZONE_SUFFIX_PATTERN = /(Z|[+-]\d{2}:\d{2})$/i;

function ensureUtcSuffix(isoValue: string): string {
  return HAS_TIMEZONE_SUFFIX_PATTERN.test(isoValue) ? isoValue : `${isoValue}Z`;
}

/** Formats a backend naive-UTC ISO timestamp for display in Asia/Bangkok
 * local time. Returns "-" for an unparseable value rather than throwing,
 * since this is only ever used for display. */
export function formatBangkok(isoUtc: string | null | undefined): string {
  if (!isoUtc) {
    return "-";
  }
  const date = new Date(ensureUtcSuffix(isoUtc));
  if (Number.isNaN(date.getTime())) {
    return "-";
  }
  const formatted = new Intl.DateTimeFormat("th-TH", {
    timeZone: BANGKOK_TIME_ZONE,
    calendar: "gregory",
    year: "numeric",
    month: "2-digit",
    day: "2-digit",
    hour: "2-digit",
    minute: "2-digit",
  }).format(date);
  return `${formatted} น.`;
}

/** Converts a `<input type="datetime-local">` value (interpreted as
 * Bangkok wall-clock time) into the naive-UTC ISO string the backend
 * expects for created_from/created_to. Returns null for an empty or
 * unparseable input. */
export function bangkokLocalInputToUtcIso(localValue: string): string | null {
  if (!localValue) {
    return null;
  }
  const match = NAIVE_ISO_PATTERN.exec(localValue);
  if (!match) {
    return null;
  }
  const [, year, month, day, hour, minute, second] = match;
  const utcMillis =
    Date.UTC(
      Number(year),
      Number(month) - 1,
      Number(day),
      Number(hour),
      Number(minute),
      Number(second ?? "0"),
    ) -
    BANGKOK_OFFSET_MINUTES * 60 * 1000;
  return new Date(utcMillis).toISOString().replace(/\.\d{3}Z$/, "");
}

/** True when `fromIso <= toIso`, or when either bound is missing (no
 * range to validate). Both inputs are already-converted naive-UTC ISO
 * strings (see bangkokLocalInputToUtcIso). */
export function isCreatedRangeValid(
  fromIso: string | null | undefined,
  toIso: string | null | undefined,
): boolean {
  if (!fromIso || !toIso) {
    return true;
  }
  return new Date(ensureUtcSuffix(fromIso)).getTime() <= new Date(ensureUtcSuffix(toIso)).getTime();
}
