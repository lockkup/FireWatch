import {
  createContext,
  useCallback,
  useContext,
  useEffect,
  useMemo,
  useRef,
  useState,
  type ReactNode,
} from "react";

import type { FireAlert } from "../api/fireAlerts";
import { getFireAlertSummary, listFireAlertUpdates, markFireAlertsSeen } from "../api/fireAlertNotifications";
import type { FireAlertSummary } from "../api/fireAlertNotifications";
import { useAuth } from "../auth/AuthContext";
import { createAlertPoller, type AlertPoller } from "./alertPollingLoop";
import { ALERT_POLL_INTERVAL_MS } from "./pollConfig";

export interface AlertToast {
  kind: "new_alert";
  alertId: number;
  severity: FireAlert["severity"];
  riskScore: number;
}

export interface MarkSeenFailedFeedback {
  kind: "mark_seen_failed";
  alertId: number;
}

const MAX_VISIBLE_TOASTS = 5;

interface AlertNotificationContextValue {
  summary: FireAlertSummary | null;
  toasts: AlertToast[];
  actionFeedback: MarkSeenFailedFeedback | null;
  /** Bumped whenever the poller detects fire_alert data changed --
   * mounted Alert list/detail pages watch this to know when to refetch,
   * without owning any polling loop of their own. */
  invalidationVersion: number;
  dismissToast: (alertId: number) => void;
  dismissActionFeedback: () => void;
  markAllSeen: () => Promise<void>;
  /** Used by a click on an alert row/dropdown item: marks seen through
   * that id, then always resolves (never throws) so the caller can
   * still navigate even on failure -- on failure it also records safe
   * retry feedback via actionFeedback, and never locally invents a
   * lower unseen_count. */
  markSeenThroughForClick: (alertId: number) => Promise<void>;
  /** Called by AlertDetailPage immediately after a successful
   * acknowledge/resolve so the badge/dropdown reflect it right away. */
  refreshSummaryNow: () => void;
}

const AlertNotificationContext = createContext<AlertNotificationContextValue | null>(null);

export function AlertNotificationProvider({ children }: { children: ReactNode }) {
  const { status } = useAuth();
  const [summary, setSummary] = useState<FireAlertSummary | null>(null);
  const [toasts, setToasts] = useState<AlertToast[]>([]);
  const [actionFeedback, setActionFeedback] = useState<MarkSeenFailedFeedback | null>(null);
  const [invalidationVersion, setInvalidationVersion] = useState(0);
  const lastChangedAtRef = useRef<string | null>(null);
  const pollerRef = useRef<AlertPoller | null>(null);

  const handleSummary = useCallback((nextSummary: FireAlertSummary) => {
    setSummary(nextSummary);
    if (nextSummary.last_changed_at !== lastChangedAtRef.current) {
      lastChangedAtRef.current = nextSummary.last_changed_at;
      setInvalidationVersion((version) => version + 1);
    }
  }, []);

  const handleNewAlert = useCallback((alert: FireAlert) => {
    setToasts((current) => {
      if (current.some((toast) => toast.alertId === alert.alert_id)) {
        return current;
      }
      const next: AlertToast = {
        kind: "new_alert",
        alertId: alert.alert_id,
        severity: alert.severity,
        riskScore: alert.risk_score,
      };
      return [next, ...current].slice(0, MAX_VISIBLE_TOASTS);
    });
  }, []);

  useEffect(() => {
    if (status !== "authenticated") {
      pollerRef.current?.stop();
      pollerRef.current = null;
      return;
    }

    const poller = createAlertPoller(
      {
        fetchSummary: (signal) => getFireAlertSummary(signal),
        fetchUpdates: (afterAlertId, limit, signal) => listFireAlertUpdates(afterAlertId, limit, signal),
        onSummary: handleSummary,
        onNewAlert: handleNewAlert,
      },
      { intervalMs: ALERT_POLL_INTERVAL_MS },
    );
    pollerRef.current = poller;
    poller.start();

    return () => {
      poller.stop();
      pollerRef.current = null;
    };
  }, [status, handleSummary, handleNewAlert]);

  const dismissToast = useCallback((alertId: number) => {
    setToasts((current) => current.filter((toast) => toast.alertId !== alertId));
  }, []);

  const dismissActionFeedback = useCallback(() => {
    setActionFeedback(null);
  }, []);

  const refreshSummaryNow = useCallback(() => {
    pollerRef.current?.poke();
  }, []);

  const markSeenThroughForClick = useCallback(async (alertId: number) => {
    try {
      const updated = await markFireAlertsSeen(alertId);
      setSummary(updated);
      setActionFeedback(null);
    } catch {
      // Never falsify badge state on failure -- summary is left exactly
      // as the server last confirmed it. Safe retry feedback only; the
      // error itself is never logged (see src/scopeGuards.test.ts).
      setActionFeedback({ kind: "mark_seen_failed", alertId });
    }
  }, []);

  const markAllSeen = useCallback(async () => {
    if (summary?.latest_alert_id == null) {
      return;
    }
    await markSeenThroughForClick(summary.latest_alert_id);
  }, [summary, markSeenThroughForClick]);

  const value = useMemo<AlertNotificationContextValue>(
    () => ({
      summary,
      toasts,
      actionFeedback,
      invalidationVersion,
      dismissToast,
      dismissActionFeedback,
      markAllSeen,
      markSeenThroughForClick,
      refreshSummaryNow,
    }),
    [
      summary,
      toasts,
      actionFeedback,
      invalidationVersion,
      dismissToast,
      dismissActionFeedback,
      markAllSeen,
      markSeenThroughForClick,
      refreshSummaryNow,
    ],
  );

  return <AlertNotificationContext.Provider value={value}>{children}</AlertNotificationContext.Provider>;
}

export function useAlertNotifications(): AlertNotificationContextValue {
  const context = useContext(AlertNotificationContext);
  if (!context) {
    throw new Error("useAlertNotifications() must be used within an <AlertNotificationProvider>");
  }
  return context;
}
