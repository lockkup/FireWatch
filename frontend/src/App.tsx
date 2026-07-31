import { Navigate, Route, Routes } from "react-router-dom";

import { AlertsLayout } from "./layouts/AlertsLayout/AlertsLayout";
import { MonitoringLayout } from "./layouts/MonitoringLayout/MonitoringLayout";
import { AuthProvider } from "./auth/AuthContext";
import { ProtectedRoute } from "./auth/ProtectedRoute";
import { ToastStack } from "./components/ToastStack/ToastStack";
import { AlertNotificationProvider } from "./notifications/AlertNotificationContext";
import { AlertDetailPage } from "./pages/Alerts/AlertDetailPage";
import { AlertListPage } from "./pages/Alerts/AlertListPage";
import { Dashboard } from "./pages/Dashboard/Dashboard";
import { Login } from "./pages/Login/Login";
import { MonitoringAreaBoundaryEditPage } from "./pages/MonitoringAreas/MonitoringAreaBoundaryEditPage";
import { MonitoringAreaDetailPage } from "./pages/MonitoringAreas/MonitoringAreaDetailPage";
import { MonitoringAreaFormPage } from "./pages/MonitoringAreas/MonitoringAreaFormPage";
import { MonitoringAreaListPage } from "./pages/MonitoringAreas/MonitoringAreaListPage";
import { MonitoringZoneDetailPage } from "./pages/MonitoringZones/MonitoringZoneDetailPage";
import { MonitoringZoneFormPage } from "./pages/MonitoringZones/MonitoringZoneFormPage";
import { OperationsMapPage } from "./pages/OperationsMap/OperationsMapPage";

export function App() {
  return (
    <AuthProvider>
      <AlertNotificationProvider>
        <Routes>
          <Route path="/login" element={<Login />} />

          <Route element={<ProtectedRoute />}>
            <Route path="/" element={<Dashboard />} />
            <Route path="/map" element={<OperationsMapPage />} />

            <Route element={<AlertsLayout />}>
              <Route path="/alerts" element={<AlertListPage />} />
              <Route path="/alerts/:alertId" element={<AlertDetailPage />} />
            </Route>

            <Route element={<MonitoringLayout />}>
              <Route path="/monitoring-areas" element={<MonitoringAreaListPage />} />
              <Route path="/monitoring-areas/new" element={<MonitoringAreaFormPage mode="create" />} />
              <Route path="/monitoring-areas/:areaId" element={<MonitoringAreaDetailPage />} />
              <Route path="/monitoring-areas/:areaId/edit" element={<MonitoringAreaFormPage mode="edit" />} />
              <Route path="/monitoring-areas/:areaId/boundary/edit" element={<MonitoringAreaBoundaryEditPage />} />
              <Route path="/monitoring-areas/:areaId/zones/new" element={<MonitoringZoneFormPage mode="create" />} />
              <Route path="/monitoring-zones/:zoneId" element={<MonitoringZoneDetailPage />} />
              <Route path="/monitoring-zones/:zoneId/edit" element={<MonitoringZoneFormPage mode="edit" />} />
            </Route>
          </Route>

          <Route path="*" element={<Navigate to="/" replace />} />
        </Routes>
        <ToastStack />
      </AlertNotificationProvider>
    </AuthProvider>
  );
}
