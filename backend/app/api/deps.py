from fastapi import Depends, HTTPException, Request, status
from sqlalchemy.orm import Session

from app.core.config import Settings, get_settings
from app.core.constants import APP_USER_ROLES
from app.core.database import get_db
from app.core.security import (
    GENERIC_AUTH_FAILURE_MESSAGE,
    GENERIC_ROLE_FAILURE_MESSAGE,
    AuthenticationError,
    AuthPersistenceError,
)
from app.models.user import AppUser
from app.services.auth_service import AuthService

# ---- Shared FastAPI dependency plumbing for authentication (Phase 2.4a)
# and role-based authorization (Phase 2.4b). get_current_user() is the
# single place that reads the session cookie and calls
# AuthService.get_current_user() -- every endpoint that needs "who is
# making this request" (including every require_role()-protected
# endpoint) depends on this one function rather than re-implementing
# cookie parsing, session-hash lookup, or inactive/expired/revoked
# rejection itself.

_ADMIN_ROLE = "admin"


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

    def _require_role(user: AppUser = Depends(get_current_user)) -> AppUser:
        if user.role != _ADMIN_ROLE and user.role not in allowed_role_set:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN, detail=GENERIC_ROLE_FAILURE_MESSAGE
            )
        return user

    return _require_role
