from fastapi import Depends, HTTPException, Request, status
from sqlalchemy.orm import Session

from app.core.config import Settings, get_settings
from app.core.constants import APP_USER_ROLES
from app.core.database import get_db
from app.core.security import (
    GENERIC_AUTH_FAILURE_MESSAGE,
    GENERIC_CSRF_FAILURE_MESSAGE,
    GENERIC_ROLE_FAILURE_MESSAGE,
    AuthenticationError,
    AuthPersistenceError,
    CsrfValidationError,
    hash_token,
    origins_match,
    validate_csrf,
)
from app.models.user import AppUser
from app.repositories.session_repository import SessionRepository
from app.services.audit_service import (
    AUDIT_ACTION_AUTHORIZATION_DENIED,
    AUDIT_RESULT_FAILURE,
    RESOURCE_TYPE_ROUTE,
    AuditContext,
    AuditService,
    build_audit_context,
)
from app.services.auth_service import AuthService

# ---- Shared FastAPI dependency plumbing for authentication (Phase 2.4a),
# role-based authorization (Phase 2.4b), and the audit context/denial
# logging that Phase 2.4c adds on top of require_role(). get_current_user()
# is the single place that reads the session cookie and calls
# AuthService.get_current_user() -- every endpoint that needs "who is
# making this request" (including every require_role()-protected
# endpoint) depends on this one function rather than re-implementing
# cookie parsing, session-hash lookup, or inactive/expired/revoked
# rejection itself. 401 rejections from get_current_user() are not
# audited in this phase -- only a 403 role denial is (see require_role()).

_ADMIN_ROLE = "admin"
_REQUEST_ID_HEADER = "x-request-id"


class RoleConfigurationError(ValueError):
    """Raised when require_role() is given an invalid allowed-role set --
    empty, or containing a value outside APP_USER_ROLES. This is a
    developer/configuration-time error: it fires the moment require_role()
    is called (e.g. while a router module is being imported, well before
    any request arrives), never as a 401/403 response to a caller."""


def generic_auth_error() -> HTTPException:
    return HTTPException(
        status_code=status.HTTP_401_UNAUTHORIZED, detail=GENERIC_AUTH_FAILURE_MESSAGE
    )


def persistence_error() -> HTTPException:
    return HTTPException(
        status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
        detail="Authentication service is temporarily unavailable.",
    )


def authorization_denied_persistence_error() -> HTTPException:
    """A safe, generic 503 for when the required auth.authorization.denied
    audit row cannot be persisted -- deliberately distinct in wording from
    persistence_error() but identical in never exposing database or
    driver details."""
    return HTTPException(
        status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
        detail="Authorization service is temporarily unavailable.",
    )


def extract_audit_context(request: Request) -> AuditContext:
    """Builds a safe AuditContext from a Starlette Request -- only
    request_id (from an existing X-Request-Id header if present and
    valid, else a freshly generated UUID), HTTP method, the resolved
    route path (never the raw query string), source IP, and a
    length-truncated User-Agent. Never reads cookies, Authorization
    headers, or the request body."""
    return build_audit_context(
        request_id=request.headers.get(_REQUEST_ID_HEADER),
        http_method=request.method,
        route=request.url.path,
        source_ip=request.client.host if request.client else None,
        user_agent=request.headers.get("user-agent"),
    )


def get_current_user(
    request: Request,
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
) -> AppUser:
    """The one reusable source of the authenticated user, backed entirely
    by the Phase 2.4a server-side session: reads the session cookie,
    hashes it, and delegates to AuthService.get_current_user() for the
    hash lookup plus expired/revoked/unknown-session and inactive-user
    rejection -- all of that logic lives in AuthService/SessionRepository
    only, not duplicated here or in require_role() below."""
    service = AuthService(db, settings=settings)
    raw_session_token = request.cookies.get(settings.AUTH_SESSION_COOKIE_NAME)
    try:
        return service.get_current_user(raw_session_token=raw_session_token)
    except AuthenticationError as exc:
        raise generic_auth_error() from exc
    except AuthPersistenceError as exc:
        raise persistence_error() from exc


def require_role(*allowed_roles: str):
    """Dependency factory for role-gated endpoints (Phase 2.4b).

    Usage: `user: AppUser = Depends(require_role("operator"))`.

    - Validates `allowed_roles` immediately, when require_role() is
      called -- not lazily, on the first request. An empty set or any
      role outside APP_USER_ROLES raises RoleConfigurationError right
      away, which is exactly what happens at router-module import time
      (application startup) for a `Depends(require_role(...))` default
      argument, so a misconfigured role never reaches a running server.
    - The returned dependency obtains the user exclusively via
      Depends(get_current_user) -- i.e. exclusively from the validated
      server-side session. It never reads a role from the request body,
      query parameters, cookies, or headers.
    - `admin` is always allowed through, regardless of `allowed_roles`.
    - Returns the authenticated AppUser when the role check passes;
      raises 401 (via get_current_user, for missing/invalid/expired/
      revoked sessions or inactive users) or 403 (role not permitted),
      both with generic messages that reveal neither the required role(s)
      nor the caller's actual role.
    """
    if not allowed_roles:
        raise RoleConfigurationError(
            "require_role() requires at least one allowed role, got none"
        )

    unknown_roles = sorted(set(allowed_roles) - set(APP_USER_ROLES))
    if unknown_roles:
        raise RoleConfigurationError(
            f"require_role() received unknown role(s) {unknown_roles!r}; "
            f"approved roles are {sorted(APP_USER_ROLES)!r}"
        )

    allowed_role_set = frozenset(allowed_roles)
    sorted_allowed_roles = sorted(allowed_role_set)

    def _require_role(
        request: Request,
        user: AppUser = Depends(get_current_user),
        db: Session = Depends(get_db),
    ) -> AppUser:
        if user.role == _ADMIN_ROLE or user.role in allowed_role_set:
            return user

        # A denial is itself a standalone audited event -- there is no
        # larger business transaction for this request to join (it is
        # being rejected before reaching any endpoint handler), so this
        # dependency owns and commits its own audit row, exactly as
        # AuthService does for a standalone failed-login event.
        context = extract_audit_context(request)
        try:
            AuditService(db).record(
                action=AUDIT_ACTION_AUTHORIZATION_DENIED,
                resource_type=RESOURCE_TYPE_ROUTE,
                resource_id=context.route,
                result=AUDIT_RESULT_FAILURE,
                context=context,
                actor_user_id=user.user_id,
                metadata={"required_roles": sorted_allowed_roles},
            )
            db.commit()
        except Exception as exc:
            # Deliberately broad: never permit access if the denial
            # cannot be durably recorded, regardless of the failure's
            # exact type (a database error, or -- though not expected
            # here, since `sorted_allowed_roles` is always a small list
            # of known-good role strings -- a metadata-sanitization
            # error). Fail closed with a generic message; no database or
            # driver detail is ever included.
            db.rollback()
            raise authorization_denied_persistence_error() from exc

        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN, detail=GENERIC_ROLE_FAILURE_MESSAGE
        )

    return _require_role


# ---- CSRF enforcement for state-changing requests (Phase 2.7B) -------------
#
# Phase 2.4a's double-submit CSRF cookie/header pair (set at login,
# validated today only by POST /api/auth/logout) is generalized here
# into a reusable dependency for any other mutating endpoint --
# monitoring_zones.py's POST/PUT/DELETE routes are the first callers.
# Deliberately NOT applied to GET endpoints or to Phase 2.5's existing
# monitoring-area/area-type mutation endpoints -- retrofitting those is
# out of scope for this phase and would change already-shipped API
# behavior.

_CSRF_HEADER_NAME = "x-csrf-token"


def _csrf_error() -> HTTPException:
    return HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=GENERIC_CSRF_FAILURE_MESSAGE)


def require_csrf(
    request: Request,
    user: AppUser = Depends(get_current_user),
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
) -> AppUser:
    """Validates the double-submit CSRF cookie/header pair for the
    current session. Depends on get_current_user first, so a missing or
    invalid session always produces 401 before any CSRF or Origin check
    runs. When present, the Origin header is also checked (Phase 6.1B4 --
    origins_match(), a canonical, DNS-free comparison against
    settings.FRONTEND_ORIGIN): a missing Origin header preserves today's
    behavior (a non-browser caller is not rejected by this check), exactly
    one Origin header must canonically match, and more than one Origin
    header field is rejected outright -- never by combining values or
    accepting the first/any matching one. Any Origin rejection reuses the
    same generic 403 as an ordinary CSRF failure, so a caller cannot tell
    the two apart. Looks the session up independently (by the same
    session cookie get_current_user already validated) purely to reach
    its csrf_token_hash -- AuthService.get_current_user() intentionally
    returns only the AppUser, not the UserSession, so there is no
    existing accessor for this value to reuse instead."""
    origin_values = request.headers.getlist("origin")
    if origin_values:
        if len(origin_values) != 1 or not origins_match(origin_values[0], settings.FRONTEND_ORIGIN):
            raise _csrf_error()

    raw_session_token = request.cookies.get(settings.AUTH_SESSION_COOKIE_NAME)
    session = None
    if raw_session_token:
        session = SessionRepository(db).find_valid_session_by_token_hash(
            hash_token(raw_session_token)
        )
    if session is None:
        # Extremely unlikely given get_current_user() above already
        # required a valid session -- defensive only (e.g. a session
        # revoked in the instant between the two lookups).
        raise generic_auth_error()

    try:
        validate_csrf(
            cookie_value=request.cookies.get(settings.AUTH_CSRF_COOKIE_NAME),
            header_value=request.headers.get(_CSRF_HEADER_NAME),
            expected_hash=session.csrf_token_hash,
        )
    except CsrfValidationError as exc:
        raise _csrf_error() from exc

    return user
