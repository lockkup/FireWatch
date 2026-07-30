from fastapi import APIRouter, Depends, HTTPException, Request, Response, status
from sqlalchemy.orm import Session

from app.api.deps import extract_audit_context, generic_auth_error, get_current_user, persistence_error
from app.core.config import Settings, get_settings
from app.core.database import get_db
from app.core.login_rate_limiter import (
    LoginRateLimiter,
    LoginRateLimiterCapacityError,
    LoginRateLimitExceeded,
    get_login_rate_limiter,
)
from app.core.security import (
    GENERIC_CSRF_FAILURE_MESSAGE,
    AuthenticationError,
    AuthPersistenceError,
    CsrfValidationError,
    csrf_cookie_delete_kwargs,
    csrf_cookie_kwargs,
    origins_match,
    session_cookie_delete_kwargs,
    session_cookie_kwargs,
)
from app.models.user import AppUser
from app.schemas.auth import CurrentUserResponse, LoginRequest, LoginResponse
from app.services.auth_service import AuthService

router = APIRouter(prefix="/auth", tags=["auth"])

_CSRF_HEADER_NAME = "x-csrf-token"

_RATE_LIMIT_MESSAGE = "Too many login attempts. Please try again later."
_RATE_LIMIT_UNAVAILABLE_MESSAGE = "Login is temporarily unavailable. Please try again later."


def _csrf_error() -> HTTPException:
    return HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=GENERIC_CSRF_FAILURE_MESSAGE)


def _rate_limited_error(retry_after_seconds: int) -> HTTPException:
    """HTTP 429 -- deliberately never the same response as
    generic_auth_error()'s 401, so a client can distinguish "try again
    later" from "invalid credentials" without this response ever
    revealing which bucket (source or username) triggered the block, the
    username's existence, or any attempt count."""
    return HTTPException(
        status_code=status.HTTP_429_TOO_MANY_REQUESTS,
        detail=_RATE_LIMIT_MESSAGE,
        headers={"Retry-After": str(retry_after_seconds), "Cache-Control": "no-store"},
    )


def _rate_limiter_unavailable_error() -> HTTPException:
    return HTTPException(
        status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
        detail=_RATE_LIMIT_UNAVAILABLE_MESSAGE,
        headers={"Cache-Control": "no-store"},
    )


def _validate_login_origin(request: Request, settings: Settings) -> None:
    """Defense-in-depth for the login endpoint specifically -- login has
    no pre-existing CSRF session token to check (there is no session yet),
    so a browser-originated cross-site login POST is instead rejected by
    a canonical Origin match (Phase 6.1B4 -- origins_match(), which
    normalizes scheme/hostname case and default-port equivalence without
    DNS lookups or substring matching) against the configured
    FRONTEND_ORIGIN. A request with no Origin header at all (a non-browser
    client: curl, server-to-server tooling, or a test) is not rejected by
    this check -- only a *present but mismatched or malformed* Origin is.
    More than one Origin header field is rejected outright -- the first or
    any matching value is never accepted from a multi-valued header, and
    values are never combined before comparison. Runs before rate limiting
    (see login() below), so a cross-origin rejection never consumes
    rate-limit quota."""
    origin_values = request.headers.getlist("origin")
    if not origin_values:
        return
    if len(origin_values) != 1:
        raise generic_auth_error()
    if not origins_match(origin_values[0], settings.FRONTEND_ORIGIN):
        raise generic_auth_error()


def _enforce_login_rate_limit(request: Request, username: str, limiter: LoginRateLimiter) -> None:
    """Evaluates the source-identifier bucket (only when
    Request.client.host is actually available -- never a forwarding
    header, and never a shared "unknown source" bucket when it is
    missing) and the normalized-username bucket together as one atomic
    dual-policy decision (Phase 6.1B3R repair: this endpoint previously
    called check_and_consume_source() and check_and_consume_username()
    as two separately locked operations, which could not represent one
    atomic decision for a single login attempt -- see
    LoginRateLimiter.check_and_consume_login()). Raises a safe 429/503
    and stops immediately -- before AuthService is ever constructed, so
    a blocked or capacity-exhausted request never performs Argon2
    verification or queries the user repository."""
    source_identifier = request.client.host if request.client is not None and request.client.host else None
    try:
        limiter.check_and_consume_login(source_identifier=source_identifier, username=username)
    except LoginRateLimitExceeded as exc:
        raise _rate_limited_error(exc.retry_after_seconds) from exc
    except LoginRateLimiterCapacityError as exc:
        raise _rate_limiter_unavailable_error() from exc


@router.post("/login", response_model=LoginResponse)
def login(
    payload: LoginRequest,
    request: Request,
    response: Response,
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
) -> LoginResponse:
    _validate_login_origin(request, settings)

    limiter: LoginRateLimiter | None = None
    if settings.AUTH_LOGIN_RATE_LIMIT_ENABLED:
        limiter = get_login_rate_limiter(settings)
        _enforce_login_rate_limit(request, payload.username, limiter)

    service = AuthService(db, settings=settings)
    try:
        result = service.login(
            username=payload.username,
            password=payload.password,
            user_agent=request.headers.get("user-agent"),
            ip_address=request.client.host if request.client else None,
            audit_context=extract_audit_context(request),
        )
    except AuthenticationError as exc:
        raise generic_auth_error() from exc
    except AuthPersistenceError as exc:
        raise persistence_error() from exc

    # A successful login clears only the username bucket -- the source
    # bucket is deliberately preserved (Phase 6.1B3 section H): a client
    # with valid credentials must not be able to create unlimited
    # sessions or perform unlimited Argon2/database work from one
    # source.
    if limiter is not None:
        limiter.clear_username(payload.username)

    max_age_seconds = settings.AUTH_SESSION_HOURS * 3600
    response.set_cookie(
        value=result.raw_session_token,
        **session_cookie_kwargs(settings, max_age_seconds=max_age_seconds),
    )
    response.set_cookie(
        value=result.raw_csrf_token,
        **csrf_cookie_kwargs(settings, max_age_seconds=max_age_seconds),
    )

    return LoginResponse(user=CurrentUserResponse.model_validate(result.user))


@router.post("/logout")
def logout(
    request: Request,
    response: Response,
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
) -> dict:
    service = AuthService(db, settings=settings)
    raw_session_token = request.cookies.get(settings.AUTH_SESSION_COOKIE_NAME)
    csrf_cookie = request.cookies.get(settings.AUTH_CSRF_COOKIE_NAME)
    csrf_header = request.headers.get(_CSRF_HEADER_NAME)

    try:
        service.logout(
            raw_session_token=raw_session_token,
            csrf_cookie=csrf_cookie,
            csrf_header=csrf_header,
            audit_context=extract_audit_context(request),
        )
    except AuthenticationError as exc:
        raise generic_auth_error() from exc
    except CsrfValidationError as exc:
        raise _csrf_error() from exc
    except AuthPersistenceError as exc:
        raise persistence_error() from exc

    response.delete_cookie(**session_cookie_delete_kwargs(settings))
    response.delete_cookie(**csrf_cookie_delete_kwargs(settings))
    return {"status": "ok"}


@router.get("/me", response_model=CurrentUserResponse)
def read_current_user(user: AppUser = Depends(get_current_user)) -> CurrentUserResponse:
    return CurrentUserResponse.model_validate(user)
