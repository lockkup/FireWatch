import type { FireAlert } from "../api/fireAlerts";
import type { FireAlertSummary, FireAlertUpdatesPage } from "../api/fireAlertNotifications";

/**
 * The single, dedicated Phase 4B poll loop -- this is the only module
 * in the application permitted to schedule timer-based polling (see
 * src/scopeGuards.test.ts, which forbids it everywhere else). A pure,
 * framework-agnostic state machine (no React, no DOM assumptions beyond
 * document.hidden/navigator.onLine/visibilitychange/focus/online) so it
 * can be unit-tested with fake timers directly; src/notifications/
 * AlertNotificationContext.tsx is the only caller.
 *
 * Guarantees:
 * - Recursive setTimeout, never setInterval -- the next request is only
 *   ever scheduled from the previous cycle's own `finally` block, after
 *   it has fully settled, so requests never overlap.
 * - Stops entirely (no timer running at all) while document.hidden or
 *   navigator.onLine is false -- visibilitychange/focus/online listeners
 *   are the only way a paused loop resumes.
 * - poke() (used for the immediate-refresh events above) aborts any
 *   in-flight request and starts a fresh cycle immediately; a
 *   generation counter ensures the aborted cycle's own `finally` never
 *   schedules a stray duplicate timer once poke() has already started
 *   a new one.
 * - Capped exponential backoff on failure, reset to the base interval
 *   after the next success.
 */

export interface AlertPollerCallbacks {
  fetchSummary: (signal: AbortSignal) => Promise<FireAlertSummary>;
  fetchUpdates: (afterAlertId: number, limit: number, signal: AbortSignal) => Promise<FireAlertUpdatesPage>;
  /** Called after every successful cycle (isFirstPoll is true only for
   * the very first successful poll -- the baseline-establishing one). */
  onSummary: (summary: FireAlertSummary, isFirstPoll: boolean) => void;
  /** Called once per genuinely-new alert, only for cycles after the
   * baseline has been established -- never for the first poll. */
  onNewAlert: (alert: FireAlert) => void;
}

export interface AlertPollerOptions {
  intervalMs: number;
  updatesPageSize?: number;
  maxCatchUpPages?: number;
  maxBackoffMs?: number;
}

export interface AlertPoller {
  start: () => void;
  stop: () => void;
  /** Immediate refresh, used for visibility/focus/online -- exported
   * mainly for direct unit testing; the loop wires it to those events
   * itself once started. */
  poke: () => void;
}

const DEFAULT_UPDATES_PAGE_SIZE = 50;
const DEFAULT_MAX_CATCH_UP_PAGES = 20;
const DEFAULT_MAX_BACKOFF_MS = 5 * 60 * 1000;

export function createAlertPoller(callbacks: AlertPollerCallbacks, options: AlertPollerOptions): AlertPoller {
  const updatesPageSize = options.updatesPageSize ?? DEFAULT_UPDATES_PAGE_SIZE;
  const maxCatchUpPages = options.maxCatchUpPages ?? DEFAULT_MAX_CATCH_UP_PAGES;
  const maxBackoffMs = options.maxBackoffMs ?? DEFAULT_MAX_BACKOFF_MS;

  let stopped = true;
  let timeoutId: ReturnType<typeof setTimeout> | undefined;
  let controller: AbortController | null = null;
  let failureCount = 0;
  let generation = 0;

  // In-memory live-transport state only -- never the server-side
  // per-user "seen" cursor (that lives in FireAlertSummary.last_seen_alert_id
  // and is only ever advanced via POST /api/fire-alerts/seen).
  let pollCursor: number | null = null;
  let lastChangedAt: string | null = null;
  const shownAlertIds = new Set<number>();

  function isPausedByEnvironment(): boolean {
    return document.hidden || !navigator.onLine;
  }

  function computeDelay(): number {
    if (failureCount === 0) {
      return options.intervalMs;
    }
    return Math.min(options.intervalMs * 2 ** failureCount, maxBackoffMs);
  }

  function schedule(delay: number) {
    clearTimeout(timeoutId);
    timeoutId = setTimeout(() => {
      void runOnce();
    }, delay);
  }

  async function runOnce(): Promise<void> {
    if (stopped || isPausedByEnvironment()) {
      return;
    }
    const myGeneration = ++generation;
    controller = new AbortController();

    try {
      const summary = await callbacks.fetchSummary(controller.signal);
      if (stopped || myGeneration !== generation) {
        return;
      }

      const isFirstPoll = pollCursor === null;
      if (isFirstPoll) {
        pollCursor = summary.latest_alert_id ?? 0;
      } else if (summary.last_changed_at !== lastChangedAt) {
        // Not the first poll, so pollCursor was already established
        // above on an earlier cycle -- never null here.
        let after: number = pollCursor ?? 0;
        for (let page = 0; page < maxCatchUpPages; page += 1) {
          const result = await callbacks.fetchUpdates(after, updatesPageSize, controller.signal);
          if (stopped || myGeneration !== generation) {
            return;
          }
          for (const alert of result.items) {
            if (!shownAlertIds.has(alert.alert_id)) {
              shownAlertIds.add(alert.alert_id);
              callbacks.onNewAlert(alert);
            }
          }
          after = result.next_after_alert_id;
          pollCursor = after;
          if (!result.has_more) {
            break;
          }
        }
      }

      lastChangedAt = summary.last_changed_at;
      callbacks.onSummary(summary, isFirstPoll);
      failureCount = 0;
    } catch (error) {
      if (error instanceof DOMException && error.name === "AbortError") {
        return;
      }
      failureCount += 1;
    } finally {
      if (!stopped && myGeneration === generation) {
        schedule(computeDelay());
      }
    }
  }

  function poke() {
    if (stopped) {
      return;
    }
    clearTimeout(timeoutId);
    controller?.abort();
    void runOnce();
  }

  function handleVisibilityChange() {
    if (!document.hidden) {
      poke();
    }
  }

  function handleFocus() {
    poke();
  }

  function handleOnline() {
    poke();
  }

  function start() {
    if (!stopped) {
      return;
    }
    stopped = false;
    document.addEventListener("visibilitychange", handleVisibilityChange);
    window.addEventListener("focus", handleFocus);
    window.addEventListener("online", handleOnline);
    void runOnce();
  }

  function stop() {
    stopped = true;
    clearTimeout(timeoutId);
    controller?.abort();
    document.removeEventListener("visibilitychange", handleVisibilityChange);
    window.removeEventListener("focus", handleFocus);
    window.removeEventListener("online", handleOnline);
  }

  return { start, stop, poke };
}
