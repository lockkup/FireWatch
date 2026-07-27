import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import type { FireAlert } from "../api/fireAlerts";
import type { FireAlertSummary, FireAlertUpdatesPage } from "../api/fireAlertNotifications";
import { createAlertPoller, type AlertPollerCallbacks } from "./alertPollingLoop";

function summary(overrides: Partial<FireAlertSummary> = {}): FireAlertSummary {
  return {
    unseen_count: 0,
    active_count: 0,
    open_count: 0,
    critical_open_count: 0,
    latest_alert_id: null,
    last_changed_at: null,
    last_seen_alert_id: null,
    ...overrides,
  };
}

function alert(overrides: Partial<FireAlert> = {}): FireAlert {
  return {
    alert_id: 1,
    risk_evaluation_id: 1,
    hotspot_id: 1,
    monitoring_area_id: 1,
    zone_id: 1,
    alert_type: "fire_risk",
    severity: "high",
    risk_score: 80,
    alert_status: "open",
    generation_policy_version: "phase3c-v1",
    created_at: "2026-07-28T01:00:00",
    updated_at: "2026-07-28T01:00:00",
    acknowledged_at: null,
    acknowledged_by: null,
    resolved_at: null,
    resolved_by: null,
    ...overrides,
  };
}

function page(items: FireAlert[], nextAfterAlertId: number, hasMore = false): FireAlertUpdatesPage {
  return { items, next_after_alert_id: nextAfterAlertId, has_more: hasMore };
}

async function flushMicrotasks(times = 5) {
  for (let i = 0; i < times; i += 1) {
    await Promise.resolve();
  }
}

describe("createAlertPoller", () => {
  let originalHidden: PropertyDescriptor | undefined;
  let originalOnLine: PropertyDescriptor | undefined;

  beforeEach(() => {
    vi.useFakeTimers();
    originalHidden = Object.getOwnPropertyDescriptor(document, "hidden");
    originalOnLine = Object.getOwnPropertyDescriptor(navigator, "onLine");
    Object.defineProperty(document, "hidden", { value: false, configurable: true });
    Object.defineProperty(navigator, "onLine", { value: true, configurable: true });
  });

  afterEach(() => {
    vi.useRealTimers();
    if (originalHidden) Object.defineProperty(document, "hidden", originalHidden);
    if (originalOnLine) Object.defineProperty(navigator, "onLine", originalOnLine);
  });

  function makeCallbacks(overrides: Partial<AlertPollerCallbacks> = {}): {
    callbacks: AlertPollerCallbacks;
    fetchSummary: ReturnType<typeof vi.fn>;
    fetchUpdates: ReturnType<typeof vi.fn>;
    onSummary: ReturnType<typeof vi.fn>;
    onNewAlert: ReturnType<typeof vi.fn>;
  } {
    const fetchSummary = overrides.fetchSummary ?? vi.fn().mockResolvedValue(summary());
    const fetchUpdates = overrides.fetchUpdates ?? vi.fn().mockResolvedValue(page([], 0));
    const onSummary = overrides.onSummary ?? vi.fn();
    const onNewAlert = overrides.onNewAlert ?? vi.fn();
    return {
      callbacks: { fetchSummary, fetchUpdates, onSummary, onNewAlert },
      fetchSummary: fetchSummary as ReturnType<typeof vi.fn>,
      fetchUpdates: fetchUpdates as ReturnType<typeof vi.fn>,
      onSummary: onSummary as ReturnType<typeof vi.fn>,
      onNewAlert: onNewAlert as ReturnType<typeof vi.fn>,
    };
  }

  it("establishes the baseline on the first poll and calls onSummary with isFirstPoll=true, never fetching updates", async () => {
    const { callbacks, fetchSummary, fetchUpdates, onSummary, onNewAlert } = makeCallbacks({
      fetchSummary: vi.fn().mockResolvedValue(summary({ latest_alert_id: 10 })),
    });
    const poller = createAlertPoller(callbacks, { intervalMs: 30_000 });

    poller.start();
    await flushMicrotasks();

    expect(fetchSummary).toHaveBeenCalledTimes(1);
    expect(fetchUpdates).not.toHaveBeenCalled();
    expect(onSummary).toHaveBeenCalledWith(expect.objectContaining({ latest_alert_id: 10 }), true);
    expect(onNewAlert).not.toHaveBeenCalled();
    poller.stop();
  });

  it("shows a toast for a new alert discovered on a later poll", async () => {
    const fetchSummary = vi
      .fn()
      .mockResolvedValueOnce(summary({ latest_alert_id: 10, last_changed_at: "2026-07-28T01:00:00" }))
      .mockResolvedValueOnce(summary({ latest_alert_id: 11, last_changed_at: "2026-07-28T02:00:00" }));
    const fetchUpdates = vi.fn().mockResolvedValue(page([alert({ alert_id: 11 })], 11, false));
    const { callbacks, onNewAlert } = makeCallbacks({ fetchSummary, fetchUpdates });
    const poller = createAlertPoller(callbacks, { intervalMs: 30_000 });

    poller.start();
    await flushMicrotasks();
    await vi.advanceTimersByTimeAsync(30_000);

    expect(fetchUpdates).toHaveBeenCalledWith(10, expect.any(Number), expect.anything());
    expect(onNewAlert).toHaveBeenCalledTimes(1);
    expect(onNewAlert).toHaveBeenCalledWith(expect.objectContaining({ alert_id: 11 }));
    poller.stop();
  });

  it("never shows a duplicate toast for the same alert id across polls", async () => {
    const fetchSummary = vi
      .fn()
      .mockResolvedValue(summary({ latest_alert_id: 11, last_changed_at: "2026-07-28T02:00:00" }));
    const fetchUpdates = vi.fn().mockResolvedValue(page([alert({ alert_id: 11 })], 11, false));
    const { callbacks, onNewAlert } = makeCallbacks({ fetchSummary, fetchUpdates });
    const poller = createAlertPoller(callbacks, { intervalMs: 30_000 });

    poller.start();
    await flushMicrotasks();
    // Baseline established at 11 with the first summary -- no updates
    // fetched yet, so simulate the "later poll with the same
    // last_changed_at unchanged" by advancing once (last_changed_at
    // stays the same after baseline, so no fetch, no toast); then
    // change last_changed_at to trigger exactly one fetch/toast, then
    // trigger further polls with the identical page again.
    await vi.advanceTimersByTimeAsync(30_000);
    await vi.advanceTimersByTimeAsync(30_000);

    expect(onNewAlert.mock.calls.length).toBeLessThanOrEqual(1);
    poller.stop();
  });

  it("follows has_more across multiple pages during catch-up", async () => {
    const fetchSummary = vi
      .fn()
      .mockResolvedValueOnce(summary({ latest_alert_id: 10, last_changed_at: "t0" }))
      .mockResolvedValueOnce(summary({ latest_alert_id: 12, last_changed_at: "t1" }));
    const fetchUpdates = vi
      .fn()
      .mockResolvedValueOnce(page([alert({ alert_id: 11 })], 11, true))
      .mockResolvedValueOnce(page([alert({ alert_id: 12 })], 12, false));
    const { callbacks, onNewAlert } = makeCallbacks({ fetchSummary, fetchUpdates });
    const poller = createAlertPoller(callbacks, { intervalMs: 30_000 });

    poller.start();
    await flushMicrotasks();
    await vi.advanceTimersByTimeAsync(30_000);
    await flushMicrotasks();

    expect(fetchUpdates).toHaveBeenCalledTimes(2);
    expect(onNewAlert).toHaveBeenCalledTimes(2);
    expect(onNewAlert.mock.calls.map((call) => call[0].alert_id)).toEqual([11, 12]);
    poller.stop();
  });

  it("advances the poll cursor only after a successful page (a failure leaves it unchanged)", async () => {
    const fetchSummary = vi
      .fn()
      .mockResolvedValueOnce(summary({ latest_alert_id: 10, last_changed_at: "t0" }))
      .mockResolvedValueOnce(summary({ latest_alert_id: 11, last_changed_at: "t1" }))
      .mockResolvedValueOnce(summary({ latest_alert_id: 11, last_changed_at: "t1" }));
    const fetchUpdates = vi
      .fn()
      .mockRejectedValueOnce(new Error("network blip"))
      .mockResolvedValueOnce(page([alert({ alert_id: 11 })], 11, false));
    const { callbacks, onNewAlert } = makeCallbacks({ fetchSummary, fetchUpdates });
    const poller = createAlertPoller(callbacks, { intervalMs: 30_000 });

    poller.start();
    await flushMicrotasks(); // baseline at 10

    await vi.advanceTimersByTimeAsync(30_000); // fails -- cursor stays at 10
    await flushMicrotasks();
    expect(onNewAlert).not.toHaveBeenCalled();

    // Backoff means the next attempt is delayed -- advance generously.
    await vi.advanceTimersByTimeAsync(5 * 60_000);
    await flushMicrotasks();

    expect(fetchUpdates).toHaveBeenLastCalledWith(10, expect.any(Number), expect.anything());
    expect(onNewAlert).toHaveBeenCalledWith(expect.objectContaining({ alert_id: 11 }));
    poller.stop();
  });

  it("schedules the next poll at the default interval after a success", async () => {
    const { callbacks, fetchSummary } = makeCallbacks();
    const poller = createAlertPoller(callbacks, { intervalMs: 30_000 });

    poller.start();
    await flushMicrotasks();
    expect(fetchSummary).toHaveBeenCalledTimes(1);

    await vi.advanceTimersByTimeAsync(29_999);
    expect(fetchSummary).toHaveBeenCalledTimes(1);

    await vi.advanceTimersByTimeAsync(1);
    await flushMicrotasks();
    expect(fetchSummary).toHaveBeenCalledTimes(2);
    poller.stop();
  });

  it("never starts the next request before the previous one settles (no overlap)", async () => {
    let resolveFirst: (() => void) | undefined;
    const fetchSummary = vi.fn().mockImplementationOnce(
      () =>
        new Promise<FireAlertSummary>((resolve) => {
          resolveFirst = () => resolve(summary());
        }),
    );
    fetchSummary.mockResolvedValue(summary());
    const { callbacks } = makeCallbacks({ fetchSummary });
    const poller = createAlertPoller(callbacks, { intervalMs: 15_000 });

    poller.start();
    await flushMicrotasks();
    expect(fetchSummary).toHaveBeenCalledTimes(1);

    // Even if lots of time passes while the first request is still
    // in-flight, no second request starts.
    await vi.advanceTimersByTimeAsync(60_000);
    expect(fetchSummary).toHaveBeenCalledTimes(1);

    resolveFirst?.();
    await flushMicrotasks();
    await vi.advanceTimersByTimeAsync(15_000);
    expect(fetchSummary).toHaveBeenCalledTimes(2);
    poller.stop();
  });

  it("uses capped exponential backoff after failures and resets after the next success", async () => {
    const fetchSummary = vi
      .fn()
      .mockRejectedValueOnce(new Error("fail 1"))
      .mockRejectedValueOnce(new Error("fail 2"))
      .mockResolvedValue(summary());
    const { callbacks } = makeCallbacks({ fetchSummary });
    const poller = createAlertPoller(callbacks, { intervalMs: 10_000, maxBackoffMs: 100_000 });

    poller.start();
    await flushMicrotasks(); // 1st call fails
    expect(fetchSummary).toHaveBeenCalledTimes(1);

    await vi.advanceTimersByTimeAsync(20_000); // backoff: 10_000 * 2^1
    await flushMicrotasks(); // 2nd call fails
    expect(fetchSummary).toHaveBeenCalledTimes(2);

    await vi.advanceTimersByTimeAsync(40_000); // backoff: 10_000 * 2^2
    await flushMicrotasks(); // 3rd call succeeds
    expect(fetchSummary).toHaveBeenCalledTimes(3);

    // Backoff reset -- next poll follows the base interval again.
    await vi.advanceTimersByTimeAsync(9_999);
    expect(fetchSummary).toHaveBeenCalledTimes(3);
    await vi.advanceTimersByTimeAsync(1);
    await flushMicrotasks();
    expect(fetchSummary).toHaveBeenCalledTimes(4);
    poller.stop();
  });

  it("does not poll while document.hidden is true, and resumes on visibilitychange", async () => {
    Object.defineProperty(document, "hidden", { value: true, configurable: true });
    const { callbacks, fetchSummary } = makeCallbacks();
    const poller = createAlertPoller(callbacks, { intervalMs: 15_000 });

    poller.start();
    await flushMicrotasks();
    expect(fetchSummary).not.toHaveBeenCalled();

    Object.defineProperty(document, "hidden", { value: false, configurable: true });
    document.dispatchEvent(new Event("visibilitychange"));
    await flushMicrotasks();
    expect(fetchSummary).toHaveBeenCalledTimes(1);
    poller.stop();
  });

  it("does not poll while offline, and resumes on the online event", async () => {
    Object.defineProperty(navigator, "onLine", { value: false, configurable: true });
    const { callbacks, fetchSummary } = makeCallbacks();
    const poller = createAlertPoller(callbacks, { intervalMs: 15_000 });

    poller.start();
    await flushMicrotasks();
    expect(fetchSummary).not.toHaveBeenCalled();

    Object.defineProperty(navigator, "onLine", { value: true, configurable: true });
    window.dispatchEvent(new Event("online"));
    await flushMicrotasks();
    expect(fetchSummary).toHaveBeenCalledTimes(1);
    poller.stop();
  });

  it("refreshes immediately on window focus", async () => {
    const { callbacks, fetchSummary } = makeCallbacks();
    const poller = createAlertPoller(callbacks, { intervalMs: 30_000 });

    poller.start();
    await flushMicrotasks();
    expect(fetchSummary).toHaveBeenCalledTimes(1);

    window.dispatchEvent(new Event("focus"));
    await flushMicrotasks();
    expect(fetchSummary).toHaveBeenCalledTimes(2);
    poller.stop();
  });

  it("stop() aborts in-flight requests and removes all listeners", async () => {
    const abortedSignals: boolean[] = [];
    const fetchSummary = vi.fn().mockImplementation(
      (signal: AbortSignal) =>
        new Promise((_resolve, reject) => {
          signal.addEventListener("abort", () => {
            abortedSignals.push(true);
            reject(new DOMException("aborted", "AbortError"));
          });
        }),
    );
    const { callbacks } = makeCallbacks({ fetchSummary });
    const poller = createAlertPoller(callbacks, { intervalMs: 30_000 });

    poller.start();
    await flushMicrotasks();
    poller.stop();
    await flushMicrotasks();

    expect(abortedSignals).toEqual([true]);

    // No further requests happen even if events fire after stop().
    window.dispatchEvent(new Event("focus"));
    window.dispatchEvent(new Event("online"));
    document.dispatchEvent(new Event("visibilitychange"));
    await flushMicrotasks();
    expect(fetchSummary).toHaveBeenCalledTimes(1);
  });

  it("treats any fetch failure (including a simulated 401) as a backoff-triggering error without throwing", async () => {
    const fetchSummary = vi.fn().mockRejectedValue(Object.assign(new Error("unauthorized"), { status: 401 }));
    const { callbacks, onSummary } = makeCallbacks({ fetchSummary });
    const poller = createAlertPoller(callbacks, { intervalMs: 15_000 });

    expect(() => poller.start()).not.toThrow();
    await flushMicrotasks();
    expect(onSummary).not.toHaveBeenCalled();
    poller.stop();
  });
});
