from sqlalchemy.orm import Session

from app.models.audit_log import AuditLog


class AuditLogRepository:
    """Persistence-only, append-only access to audit_log.

    Audit rows are immutable once written -- there is deliberately no
    update or delete method here, matching the model's no-soft-delete,
    no-updated_at design. Like every other repository in this project,
    this class only ever flushes; it never commits or rolls back the
    caller's transaction (see AuditService and the service that owns the
    surrounding business transaction, e.g. AuthService).
    """

    def __init__(self, db: Session) -> None:
        self._db = db

    def add_audit_log(self, audit_log: AuditLog) -> AuditLog:
        self._db.add(audit_log)
        self._db.flush()
        return audit_log
