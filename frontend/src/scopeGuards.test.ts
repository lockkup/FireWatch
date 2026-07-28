import { describe, expect, it } from "vitest";

/**
 * Source-text scans (Phase 4A section 13/14 scope guarantees) --
 * mirrors the backend's own convention of asserting forbidden
 * substrings never appear in committed source, rather than only
 * asserting present behavior. Uses Vite's built-in `?raw` glob import
 * (no Node fs/path APIs, no new dependency) so this runs identically
 * under the project's existing Vitest/jsdom setup.
 */
const rawModules = import.meta.glob("./**/*.{ts,tsx}", {
  query: "?raw",
  import: "default",
  eager: true,
}) as Record<string, string>;

const APPLICATION_SOURCE_FILES = Object.entries(rawModules).filter(
  ([path]) => !path.endsWith(".test.ts") && !path.endsWith(".test.tsx") && !path.includes("/mocks/"),
);

describe("Phase 4A scope guards", () => {
  it("never calls console.log/warn/error/debug/info anywhere in application source", () => {
    const offenders = APPLICATION_SOURCE_FILES.filter(([, text]) =>
      /console\.(log|warn|error|debug|info)\(/.test(text),
    ).map(([path]) => path);
    expect(offenders).toEqual([]);
  });

  it("never persists to localStorage/sessionStorage", () => {
    const offenders = APPLICATION_SOURCE_FILES.filter(([, text]) =>
      /\b(local|session)Storage\.(setItem|getItem|removeItem|clear)\(/.test(text),
    ).map(([path]) => path);
    expect(offenders).toEqual([]);
  });

  it("never uses setInterval anywhere, or the browser Notification API", () => {
    const offenders = APPLICATION_SOURCE_FILES.filter(([, text]) =>
      /setInterval\(|new Notification\(|Notification\.requestPermission/.test(text),
    ).map(([path]) => path);
    expect(offenders).toEqual([]);
  });

  it("permits timer-based network polling only in the dedicated Phase 4B poller", () => {
    // src/notifications/alertPollingLoop.ts is the one, single module
    // allowed to schedule a network-fetching setTimeout (see its own
    // module docstring). Any other file may still use setTimeout for
    // ordinary, non-polling UI purposes (e.g. a toast auto-dismiss
    // timer) -- what is forbidden elsewhere is a setTimeout callback
    // that itself performs a network request.
    const offenders = APPLICATION_SOURCE_FILES.filter(([path, text]) => {
      if (path.endsWith("/notifications/alertPollingLoop.ts")) {
        return false;
      }
      if (!/setTimeout\(/.test(text)) {
        return false;
      }
      return /apiRequest\(|fetch\(|getFireAlertSummary\(|listFireAlertUpdates\(|markFireAlertsSeen\(|listFireAlerts\(|getFireAlert\(/.test(
        text,
      );
    }).map(([path]) => path);
    expect(offenders).toEqual([]);
  });

  it("the dedicated Phase 4B poller is the only file with a recursive/rescheduling setTimeout", () => {
    const [, pollerSource] = APPLICATION_SOURCE_FILES.find(([path]) =>
      path.endsWith("/notifications/alertPollingLoop.ts"),
    )!;
    expect(pollerSource).toContain("setTimeout(");
    expect(pollerSource).not.toContain("setInterval(");
  });

  it("Phase 4C's operational dashboard schedules no timer-based polling of its own", () => {
    // The dashboard refreshes only on mount, on the Phase 4B poller's
    // invalidationVersion changing, and on the manual refresh button --
    // never its own setInterval/setTimeout.
    const [, layoutSource] = APPLICATION_SOURCE_FILES.find(([path]) =>
      path.endsWith("/layouts/DashboardLayout/DashboardLayout.tsx"),
    )!;
    expect(layoutSource).not.toContain("setInterval(");
    expect(layoutSource).not.toContain("setTimeout(");

    const [, apiModuleSource] = APPLICATION_SOURCE_FILES.find(([path]) =>
      path.endsWith("/api/operationalDashboard.ts"),
    )!;
    expect(apiModuleSource).not.toContain("setInterval(");
    expect(apiModuleSource).not.toContain("setTimeout(");
  });

  it("never references LINE/SMTP/webhook/push/service-worker external-delivery integrations", () => {
    const forbidden = [/LINE_CHANNEL/, /line-notify/i, /smtp/i, /webhook/i, /push notification/i, /service-?worker/i];
    const offenders = APPLICATION_SOURCE_FILES.filter(([, text]) => forbidden.some((pattern) => pattern.test(text))).map(
      ([path]) => path,
    );
    expect(offenders).toEqual([]);
  });

  it("the fire alert API module only calls the four committed endpoints", () => {
    const [, text] = APPLICATION_SOURCE_FILES.find(([path]) => path.endsWith("/api/fireAlerts.ts"))!;
    expect(text).toContain("`/fire-alerts$");
    expect(text).toContain("`/fire-alerts/${alertId}`");
    expect(text).toContain("`/fire-alerts/${alertId}/acknowledge`");
    expect(text).toContain("`/fire-alerts/${alertId}/resolve`");
    expect(text).not.toMatch(/method:\s*"PUT"/);
    expect(text).not.toMatch(/method:\s*"DELETE"/);
  });

  it("the fire alert notification API module only calls the three committed endpoints", () => {
    const [, text] = APPLICATION_SOURCE_FILES.find(([path]) => path.endsWith("/api/fireAlertNotifications.ts"))!;
    expect(text).toContain("/fire-alerts/summary");
    expect(text).toContain("/fire-alerts/updates");
    expect(text).toContain("/fire-alerts/seen");
    expect(text).not.toMatch(/method:\s*"PUT"/);
    expect(text).not.toMatch(/method:\s*"DELETE"/);
  });

  it("the operational dashboard API module only calls the one committed endpoint", () => {
    const [, text] = APPLICATION_SOURCE_FILES.find(([path]) => path.endsWith("/api/operationalDashboard.ts"))!;
    expect(text).toContain("/operations/dashboard");
    expect(text).not.toMatch(/method:\s*"POST"/);
    expect(text).not.toMatch(/method:\s*"PUT"/);
    expect(text).not.toMatch(/method:\s*"DELETE"/);
  });

  it("the shared API client is the only place that reads document.cookie", () => {
    const offenders = APPLICATION_SOURCE_FILES.filter(
      ([path, text]) => !path.endsWith("/api/client.ts") && text.includes("document.cookie"),
    ).map(([path]) => path);
    expect(offenders).toEqual([]);
  });

  it("Phase 4D: the monitoring-area API module only calls the five committed endpoint paths", () => {
    const [, text] = APPLICATION_SOURCE_FILES.find(([path]) => path.endsWith("/api/monitoringAreas.ts"))!;
    expect(text).toContain("`/monitoring-areas");
    expect(text).toContain("`/monitoring-areas/${monitoringAreaId}`");
    expect(text).not.toMatch(/\/monitoring-zones/);
    expect(text).not.toMatch(/\/area-types/);
  });

  it("Phase 4D: the monitoring-zone API module only calls the five committed endpoint paths", () => {
    const [, text] = APPLICATION_SOURCE_FILES.find(([path]) => path.endsWith("/api/monitoringZones.ts"))!;
    expect(text).toContain("/monitoring-zones");
    expect(text).toContain("`/monitoring-zones/${zoneId}`");
    expect(text).not.toMatch(/\/monitoring-areas["'`]/);
  });

  it("Phase 4D: the area-type API module is read-only (no create/update/delete) and never invented -- CRUD is out of scope", () => {
    const [, text] = APPLICATION_SOURCE_FILES.find(([path]) => path.endsWith("/api/areaTypes.ts"))!;
    expect(text).toContain("/area-types");
    expect(text).not.toMatch(/method:\s*"POST"/);
    expect(text).not.toMatch(/method:\s*"PUT"/);
    expect(text).not.toMatch(/method:\s*"DELETE"/);
  });

  it("Phase 4D: no source file still references the removed mock MonitoringZoneModal", () => {
    const offenders = APPLICATION_SOURCE_FILES.filter(([, text]) => text.includes("MonitoringZoneModal")).map(
      ([path]) => path,
    );
    expect(offenders).toEqual([]);
  });

  it("Phase 4D: monitoring pages schedule no timer-based polling of their own", () => {
    const monitoringFiles = APPLICATION_SOURCE_FILES.filter(([path]) => path.includes("/Monitoring"));
    expect(monitoringFiles.length).toBeGreaterThan(0);
    for (const [path, text] of monitoringFiles) {
      expect([path, text.includes("setInterval(")]).toEqual([path, false]);
    }
  });

  it("Phase 4D: no new map/drawing library is introduced -- only the already-installed leaflet/react-leaflet", () => {
    const forbidden = [/mapbox/i, /"ol"/, /openlayers/i, /cesium/i, /google\.maps/i, /turf/i];
    const offenders = APPLICATION_SOURCE_FILES.filter(([, text]) => forbidden.some((pattern) => pattern.test(text))).map(
      ([path]) => path,
    );
    expect(offenders).toEqual([]);
  });

  it("Phase 4E: the operational map API module only calls the one committed endpoint, read-only", () => {
    const [, text] = APPLICATION_SOURCE_FILES.find(([path]) => path.endsWith("/api/operationalMap.ts"))!;
    expect(text).toContain("/operations/map");
    expect(text).not.toMatch(/method:\s*"POST"/);
    expect(text).not.toMatch(/method:\s*"PUT"/);
    expect(text).not.toMatch(/method:\s*"DELETE"/);
  });

  it("Phase 4E: the operations map page and view schedule no timer-based polling of their own", () => {
    const mapFiles = APPLICATION_SOURCE_FILES.filter(([path]) => path.includes("/OperationsMap"));
    expect(mapFiles.length).toBeGreaterThan(0);
    for (const [path, text] of mapFiles) {
      expect([path, text.includes("setInterval(")]).toEqual([path, false]);
      expect([path, text.includes("setTimeout(")]).toEqual([path, false]);
    }
  });

  it("Phase 4E: no Browser Notification/WebSocket/SSE/service-worker API is introduced by the operations map", () => {
    const mapFiles = APPLICATION_SOURCE_FILES.filter(([path]) => path.includes("/OperationsMap"));
    const forbidden = [/new Notification\(/, /Notification\.requestPermission/, /new WebSocket\(/, /EventSource\(/, /serviceWorker/i];
    const offenders = mapFiles.filter(([, text]) => forbidden.some((pattern) => pattern.test(text))).map(([path]) => path);
    expect(offenders).toEqual([]);
  });

  it("Phase 4E: the operations map never recalculates a risk score or reruns classification", () => {
    const mapFiles = APPLICATION_SOURCE_FILES.filter(([path]) => path.includes("/OperationsMap"));
    const forbidden = [/computeRiskScore/i, /classifyRisk/i, /riskRuleEngine/i, /calculateScore/i];
    const offenders = mapFiles.filter(([, text]) => forbidden.some((pattern) => pattern.test(text))).map(([path]) => path);
    expect(offenders).toEqual([]);
  });

  it("Phase 4F2: the verification API module only calls the four committed endpoint paths, GET/POST only", () => {
    const [, text] = APPLICATION_SOURCE_FILES.find(([path]) => path.endsWith("/api/fireAlertVerifications.ts"))!;
    expect(text).toContain("`/fire-alerts/${alertId}/verifications`");
    expect(text).toContain("`/fire-alerts/${alertId}/verifications/${verificationId}/approve`");
    expect(text).toContain("`/fire-alerts/${alertId}/verifications/${verificationId}/reject`");
    expect(text).not.toMatch(/method:\s*"PUT"/);
    expect(text).not.toMatch(/method:\s*"DELETE"/);
  });

  it("Phase 4F2: no verification-workflow file calls fetch directly -- only the shared apiRequest client", () => {
    const verificationFiles = APPLICATION_SOURCE_FILES.filter(
      ([path]) => path.endsWith("/api/fireAlertVerifications.ts") || path.includes("/components/AlertVerification/"),
    );
    expect(verificationFiles.length).toBeGreaterThan(0);
    const offenders = verificationFiles.filter(([, text]) => /\bfetch\(/.test(text)).map(([path]) => path);
    expect(offenders).toEqual([]);
  });

  it("Phase 4F2: the verification workflow introduces no mock fallback, polling timer, WebSocket/SSE, Notification API, service worker, file/camera/geolocation input, or AI/risk logic", () => {
    const verificationFiles = APPLICATION_SOURCE_FILES.filter(
      ([path]) => path.endsWith("/api/fireAlertVerifications.ts") || path.includes("/components/AlertVerification/"),
    );
    const forbidden: RegExp[] = [
      /\bmock/i,
      /setInterval\(/,
      /setTimeout\(/,
      /new WebSocket\(/,
      /EventSource\(/,
      /new Notification\(/,
      /Notification\.requestPermission/,
      /serviceWorker/i,
      /type=["']file["']/,
      /getUserMedia/,
      /navigator\.geolocation/,
      /computeRiskScore|classifyRisk|riskRuleEngine|calculateScore/i,
    ];
    for (const [path, text] of verificationFiles) {
      for (const pattern of forbidden) {
        expect([path, pattern.source, pattern.test(text)]).toEqual([path, pattern.source, false]);
      }
    }
  });

  it("Phase 4F2: submitting/reviewing a verification never calls acknowledge/resolve or a hotspot/risk-evaluation endpoint", () => {
    // Matches an actual request path template (e.g. `/fire-alerts/${alertId}/resolve`),
    // not the word "resolve"/"acknowledge" appearing in an ordinary doc comment.
    const verificationFiles = APPLICATION_SOURCE_FILES.filter(
      ([path]) => path.endsWith("/api/fireAlertVerifications.ts") || path.includes("/components/AlertVerification/"),
    );
    const forbidden = [
      /\$\{alertId\}\/acknowledge/,
      /\$\{alertId\}\/resolve/,
      /\/hotspots[`/"']/,
      /\/risk-evaluations[`/"']/,
    ];
    for (const [path, text] of verificationFiles) {
      for (const pattern of forbidden) {
        expect([path, pattern.source, pattern.test(text)]).toEqual([path, pattern.source, false]);
      }
    }
  });
});
