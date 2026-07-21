from datetime import datetime

from sqlalchemy import (
    CheckConstraint,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    JSON,
    String,
    func,
)
from sqlalchemy.orm import Mapped, mapped_column

from app.core.constants import (
    AUDIT_LOG_ACTION_MAX_LENGTH,
    AUDIT_LOG_HTTP_METHOD_MAX_LENGTH,
    AUDIT_LOG_REQUEST_ID_MAX_LENGTH,
    AUDIT_LOG_RESOURCE_ID_MAX_LENGTH,
    AUDIT_LOG_RESOURCE_TYPE_MAX_LENGTH,
    AUDIT_LOG_RESULT_MAX_LENGTH,
    AUDIT_LOG_RESULTS,
    AUDIT_LOG_ROUTE_MAX_LENGTH,
    AUDIT_LOG_SOURCE_IP_MAX_LENGTH,
    AUDIT_LOG_USER_AGENT_MAX_LENGTH,
)
from app.core.database import Base


class AuditLog(Base):
    """One immutable audit record (Phase 2.4c — Audit Logging).

    Rows are append-only: there is no `updated_at` column, no update or
    delete repository method, and no soft-delete flag -- once written, a
    row is never modified. `actor_user_id` is nullable because a failed
    login attempt against a username that does not exist has no actor to
    attribute. `metadata_json` holds only pre-sanitized, allowlisted
    values built by AuditService/sanitize_metadata() -- raw request
    bodies, query strings, passwords, password hashes, and session/CSRF
    tokens are never stored here. Completely independent from GUTS ESS --
    no shared identifier, foreign key, or reference of any kind connects
    this table to anything outside firewatch_db.
    """

    __tablename__ = "audit_log"
    __table_args__ = (
        CheckConstraint(
            "result IN ({})".format(", ".join(repr(v) for v in AUDIT_LOG_RESULTS)),
            name="ck_audit_log_result",
        ),
        Index("ix_audit_log_resource_type_resource_id", "resource_type", "resource_id"),
    )

    audit_log_id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    actor_user_id: Mapped[int | None] = mapped_column(
        Integer,
        ForeignKey("app_user.user_id", name="fk_audit_log_actor_user_id"),
        nullable=True,
    )
    action: Mapped[str] = mapped_column(String(AUDIT_LOG_ACTION_MAX_LENGTH), nullable=False)
    resource_type: Mapped[str] = mapped_column(
        String(AUDIT_LOG_RESOURCE_TYPE_MAX_LENGTH), nullable=False
    )
    resource_id: Mapped[str | None] = mapped_column(
        String(AUDIT_LOG_RESOURCE_ID_MAX_LENGTH), nullable=True
    )
    request_id: Mapped[str | None] = mapped_column(
        String(AUDIT_LOG_REQUEST_ID_MAX_LENGTH), nullable=True, index=True
    )
    http_method: Mapped[str] = mapped_column(
        String(AUDIT_LOG_HTTP_METHOD_MAX_LENGTH), nullable=False
    )
    route: Mapped[str] = mapped_column(String(AUDIT_LOG_ROUTE_MAX_LENGTH), nullable=False)
    result: Mapped[str] = mapped_column(String(AUDIT_LOG_RESULT_MAX_LENGTH), nullable=False)
    source_ip: Mapped[str | None] = mapped_column(
        String(AUDIT_LOG_SOURCE_IP_MAX_LENGTH), nullable=True
    )
    user_agent: Mapped[str | None] = mapped_column(
        String(AUDIT_LOG_USER_AGENT_MAX_LENGTH), nullable=True
    )
    metadata_json: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime, nullable=False, server_default=func.now(), index=True
    )
