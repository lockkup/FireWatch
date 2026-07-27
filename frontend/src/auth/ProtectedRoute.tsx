import { Navigate, Outlet, useLocation } from "react-router-dom";

import { useAuth } from "./AuthContext";
import styles from "./ProtectedRoute.module.css";

/** Route guard for every authenticated page (Phase 4A). All four roles
 * (admin/operator/field_officer/viewer) are equally permitted here --
 * this component only distinguishes "has a valid session" from "does
 * not"; per-action role restrictions remain the backend's and each
 * page's own responsibility. */
export function ProtectedRoute() {
  const { status } = useAuth();
  const location = useLocation();

  if (status === "loading") {
    return (
      <div className={styles.loading} role="status" aria-live="polite">
        กำลังตรวจสอบสิทธิ์การเข้าใช้งาน…
      </div>
    );
  }

  if (status === "unauthenticated") {
    return <Navigate to="/login" replace state={{ from: location }} />;
  }

  return <Outlet />;
}
