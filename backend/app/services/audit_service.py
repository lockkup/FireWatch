import re
import uuid
from dataclasses import dataclass

from sqlalchemy.orm import Session

from app.core.constants import (
    AUDIT_LOG_HTTP_METHOD_MAX_LENGTH,
    AUDIT_LOG_REQUEST_ID_MAX_LENGTH,
    AUDIT_LOG_RESOURCE_ID_MAX_LENGTH,
    AUDIT_LOG_ROUTE_MAX_LENGTH,
    AUDIT_LOG_SOURCE_IP_MAX_LENGTH,
    AUDIT_LOG_USER_AGENT_MAX_LENGTH,
)
from app.core.security import truncate_safely
from app.models.audit_log import AuditLog
from app.repositories.audit_log_repository import AuditLogRepository

# ---- audited actions (Phase 2.4c) ------------------------------------------
#
# Exactly these five actions are audited. Ordinary successful reads (GET
# /health, GET /api/auth/me) are never audited, and 401 rejections caused
# by a missing/invalid/expired/revoked session are not audited in this
# phase either -- see deps.py's get_current_user(), which is unchanged.

AUDIT_ACTION_LOGIN_SUCCESS = "auth.login.success"
AUDIT_ACTION_LOGIN_FAILURE = "auth.login.failure"
AUDIT_ACTION_LOGOUT_SUCCESS = "auth.logout.success"
AUDIT_ACTION_AUTHORIZATION_DENIED = "auth.authorization.denied"
AUDIT_ACTION_BOOTSTRAP_ADMIN_CREATED = "auth.bootstrap_admin.created"

# Phase 2.5 -- Monitoring Area and Area Type Management API. Only
# mutations are audited; successful GET reads are never audited (see
# app/api/endpoints/area_types.py and monitoring_areas.py).
AUDIT_ACTION_AREA_TYPE_CREATED = "area_type.created"
AUDIT_ACTION_AREA_TYPE_UPDATED = "area_type.updated"
AUDIT_ACTION_AREA_TYPE_DEACTIVATED = "area_type.deactivated"
AUDIT_ACTION_MONITORING_AREA_CREATED = "monitoring_area.created"
AUDIT_ACTION_MONITORING_AREA_UPDATED = "monitoring_area.updated"
AUDIT_ACTION_MONITORING_AREA_DEACTIVATED = "monitoring_area.deactivated"

# Phase 2.6 -- District Boundary Import and Polygon Containment. A
# trusted CLI-only import (scripts/import_district_boundary.py); there
# is no HTTP endpoint for this action (Phase 2.5's JSON API still
# cannot write boundary fields -- see app/schemas/monitoring_area.py).
AUDIT_ACTION_MONITORING_AREA_BOUNDARY_IMPORTED = "monitoring_area.boundary.imported"

# Phase 6.1E-R3 -- Interactive Monitoring Boundary Drawing and
# Persistence. Distinct from the CLI-only import action above: this one
# is recorded by MonitoringAreaBoundaryService for an authenticated web
# request through PUT /api/monitoring-areas/{id}/boundary, always with
# a real actor_user_id (never None).
AUDIT_ACTION_MONITORING_AREA_BOUNDARY_EDITED = "monitoring_area.boundary.edited"

# Phase 2.7B -- Monitoring Zone Management API. Only mutations are
# audited; successful GET reads are never audited (see
# app/api/endpoints/monitoring_zones.py), matching the Phase 2.5
# convention exactly.
AUDIT_ACTION_MONITORING_ZONE_CREATED = "monitoring_zone.created"
AUDIT_ACTION_MONITORING_ZONE_UPDATED = "monitoring_zone.updated"
AUDIT_ACTION_MONITORING_ZONE_DEACTIVATED = "monitoring_zone.deactivated"

# Phase 2.9C1 -- Permanent Heat Source Management API. Only mutations
# are audited; successful GET reads are never audited (see
# app/api/endpoints/permanent_heat_sources.py), matching the Phase 2.5/
# 2.7B convention exactly.
AUDIT_ACTION_PERMANENT_HEAT_SOURCE_CREATED = "permanent_heat_source.created"
AUDIT_ACTION_PERMANENT_HEAT_SOURCE_UPDATED = "permanent_heat_source.updated"
AUDIT_ACTION_PERMANENT_HEAT_SOURCE_DEACTIVATED = "permanent_heat_source.deactivated"

# Phase 2.9C2 -- Burn Permission Lifecycle Management API. Only
# mutations are audited; successful GET reads are never audited (see
# app/api/endpoints/burn_permissions.py), matching the Phase 2.5/2.7B/
# 2.9C1 convention exactly. approve/revoke/cancel are each their own
# action, distinct from the general "updated" action used for a plain
# PUT while pending.
AUDIT_ACTION_BURN_PERMISSION_CREATED = "burn_permission.created"
AUDIT_ACTION_BURN_PERMISSION_UPDATED = "burn_permission.updated"
AUDIT_ACTION_BURN_PERMISSION_APPROVED = "burn_permission.approved"
AUDIT_ACTION_BURN_PERMISSION_REVOKED = "burn_permission.revoked"
AUDIT_ACTION_BURN_PERMISSION_CANCELLED = "burn_permission.cancelled"

# Phase 3D -- Fire Alert Query and Lifecycle Management API. Only the
# two lifecycle mutations are audited; successful GET reads (list/detail)
# are never audited, matching the Phase 2.5/2.7B/2.9C1/2.9C2 convention
# exactly. A failed acknowledge/resolve (invalid transition, not found,
# or a persistence failure) never produces an audit row of any kind --
# see app/services/fire_alert_management_service.py.
AUDIT_ACTION_FIRE_ALERT_ACKNOWLEDGED = "fire_alert.acknowledged"
AUDIT_ACTION_FIRE_ALERT_RESOLVED = "fire_alert.resolved"

AUDIT_RESULT_SUCCESS = "success"
AUDIT_RESULT_FAILURE = "failure"

RESOURCE_TYPE_APP_USER = "app_user"
RESOURCE_TYPE_USER_SESSION = "user_session"
RESOURCE_TYPE_ROUTE = "route"
RESOURCE_TYPE_AREA_TYPE = "area_type"
RESOURCE_TYPE_MONITORING_AREA = "monitoring_area"
RESOURCE_TYPE_MONITORING_ZONE = "monitoring_zone"
RESOURCE_TYPE_PERMANENT_HEAT_SOURCE = "permanent_heat_source"
RESOURCE_TYPE_BURN_PERMISSION = "burn_permission"
RESOURCE_TYPE_FIRE_ALERT = "fire_alert"

# A CLI script invocation (scripts/create_admin.py) has no HTTP
# method/route of its own -- audit_log.http_method/route are NOT NULL, so
# these synthetic values are used for that one non-HTTP audited action
# instead of leaving the columns empty or making them nullable.
CLI_HTTP_METHOD = "CLI"
CLI_ROUTE = "scripts/create_admin.py"
CLI_ROUTE_BOUNDARY_IMPORT = "scripts/import_district_boundary.py"


# ---- safe request context ---------------------------------------------------


@dataclass(frozen=True)
class AuditContext:
    """Safe, already-normalized request context for one audit row. Never
    holds cookies, headers (beyond User-Agent), request bodies, or query
    strings -- only request_id, http_method, the matched route path,
    source IP, and a length-truncated user agent."""

    request_id: str
    http_method: str
    route: str
    source_ip: str | None
    user_agent: str | None


_REQUEST_ID_PATTERN = re.compile(r"^[A-Za-z0-9._-]{1,%d}$" % AUDIT_LOG_REQUEST_ID_MAX_LENGTH)


def _normalize_request_id(request_id: str | None) -> str:
    """Uses an existing, already-valid request ID (e.g. from an incoming
    X-Request-Id header) when one is present -- but never trusts an
    arbitrarily long or malformed value verbatim. Anything missing,
    overlong, or containing characters outside a safe allowlist is
    replaced with a freshly generated UUID."""
    if request_id and _REQUEST_ID_PATTERN.match(request_id):
        return request_id
    return str(uuid.uuid4())


def build_audit_context(
    *,
    request_id: str | None,
    http_method: str,
    route: str,
    source_ip: str | None,
    user_agent: str | None,
) -> AuditContext:
    """Normalizes raw request data into a safe AuditContext. Pure
    function -- accepts plain strings, not a Request object, so it can be
    used identically from an HTTP endpoint or a CLI script (see
    scripts/create_admin.py)."""
    return AuditContext(
        request_id=_normalize_request_id(request_id),
        http_method=truncate_safely(http_method, AUDIT_LOG_HTTP_METHOD_MAX_LENGTH) or "",
        route=truncate_safely(route, AUDIT_LOG_ROUTE_MAX_LENGTH) or "",
        source_ip=truncate_safely(source_ip, AUDIT_LOG_SOURCE_IP_MAX_LENGTH),
        user_agent=truncate_safely(user_agent, AUDIT_LOG_USER_AGENT_MAX_LENGTH),
    )


# ---- metadata sanitization ---------------------------------------------------

_SENSITIVE_KEY_MARKERS = (
    "password",
    "token",
    "session",
    "csrf",
    "cookie",
    "authorization",
    "api_key",
    "apikey",
    "secret",
    "database_url",
    "connection_string",
)
_REDACTED_PLACEHOLDER = "[REDACTED]"
_MAX_SANITIZE_DEPTH = 5
_MAX_SANITIZE_ITEMS = 50


class MetadataSanitizationError(ValueError):
    """Raised when metadata cannot be safely sanitized -- it exceeds the
    depth/size limits, has a non-string key, or contains an unsupported
    value type. The message never includes the offending value itself,
    only a description of the problem (e.g. a type name), so this
    exception is always safe to display or log."""


def _is_sensitive_key(key: str) -> bool:
    lowered = key.lower()
    return any(marker in lowered for marker in _SENSITIVE_KEY_MARKERS)


def sanitize_metadata(value, *, _depth: int = 0):
    """Recursively redacts any dict key matching a sensitive-concept
    marker (password, token, session, csrf, cookie, authorization,
    api_key, secret, database_url, connection_string -- case
    insensitive). Handles nested dicts and lists up to a bounded
    depth/size. Never mutates the caller's original object -- always
    returns a new structure. Raises MetadataSanitizationError (never
    naming the offending value) if the input exceeds the depth/size
    limits or contains a key/value type this function does not support.
    """
    if _depth > _MAX_SANITIZE_DEPTH:
        raise MetadataSanitizationError("metadata exceeds the maximum allowed nesting depth")

    if isinstance(value, dict):
        if len(value) > _MAX_SANITIZE_ITEMS:
            raise MetadataSanitizationError("metadata exceeds the maximum allowed item count")
        sanitized: dict = {}
        for key, item in value.items():
            if not isinstance(key, str):
                raise MetadataSanitizationError("metadata keys must be strings")
            if _is_sensitive_key(key):
                sanitized[key] = _REDACTED_PLACEHOLDER
            else:
                sanitized[key] = sanitize_metadata(item, _depth=_depth + 1)
        return sanitized

    if isinstance(value, list):
        if len(value) > _MAX_SANITIZE_ITEMS:
            raise MetadataSanitizationError("metadata exceeds the maximum allowed item count")
        return [sanitize_metadata(item, _depth=_depth + 1) for item in value]

    if isinstance(value, (str, int, float, bool)) or value is None:
        return value

    raise MetadataSanitizationError(
        f"metadata contains an unsupported value type: {type(value).__name__}"
    )


# ---- audit service ------------------------------------------------------------


class AuditService:
    """Creates immutable audit_log rows (Phase 2.4c).

    Deliberately never commits or rolls back: add_audit_log() only ever
    flushes (see AuditLogRepository). The caller that owns the
    surrounding business transaction (AuthService for login/logout,
    require_role()'s dependency for a standalone authorization denial,
    scripts/create_admin.py for bootstrap) is responsible for calling
    db.commit() once, so the business mutation and its audit row are
    always committed -- or rolled back -- together.
    """

    def __init__(
        self, db: Session, *, audit_log_repository: AuditLogRepository | None = None
    ) -> None:
        self._db = db
        self._audit_logs = audit_log_repository or AuditLogRepository(db)

    def record(
        self,
        *,
        action: str,
        resource_type: str,
        result: str,
        context: AuditContext,
        actor_user_id: int | None = None,
        resource_id: str | None = None,
        metadata: dict | None = None,
    ) -> AuditLog:
        sanitized_metadata = sanitize_metadata(metadata) if metadata is not None else None
        audit_log = AuditLog(
            actor_user_id=actor_user_id,
            action=action,
            resource_type=resource_type,
            resource_id=truncate_safely(resource_id, AUDIT_LOG_RESOURCE_ID_MAX_LENGTH),
            request_id=context.request_id,
            http_method=context.http_method,
            route=context.route,
            result=result,
            source_ip=context.source_ip,
            user_agent=context.user_agent,
            metadata_json=sanitized_metadata,
        )
        return self._audit_logs.add_audit_log(audit_log)
