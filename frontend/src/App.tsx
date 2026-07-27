import { Navigate, Route, Routes } from "react-router-dom";

import { AlertsLayout } from "./layouts/AlertsLayout/AlertsLayout";
import { AuthProvider } from "./auth/AuthContext";
import { ProtectedRoute } from "./auth/ProtectedRoute";
import { ToastStack } from "./components/ToastStack/ToastStack";
import { AlertNotificationProvider } from "./notifications/AlertNotificationContext";
import { AlertDetailPage } from "./pages/Alerts/AlertDetailPage";
import { AlertListPage } from "./pages/Alerts/AlertListPage";
import { Dashboard } from "./pages/Dashboard/Dashboard";
import { Login } from "./pages/Login/Login";

export function App() {
  return (
    <AuthProvider>
      <AlertNotificationProvider>
        <Routes>
          <Route path="/login" element={<Login />} />

          <Route element={<ProtectedRoute />}>
            <Route path="/" element={<Dashboard />} />

            <Route element={<AlertsLayout />}>
              <Route path="/alerts" element={<AlertListPage />} />
              <Route path="/alerts/:alertId" element={<AlertDetailPage />} />
            </Route>
          </Route>

          <Route path="*" element={<Navigate to="/" replace />} />
        </Routes>
        <ToastStack />
      </AlertNotificationProvider>
    </AuthProvider>
  );
}
