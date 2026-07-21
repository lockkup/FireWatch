from fastapi import APIRouter, Depends, HTTPException, Request, Response, status
from sqlalchemy.orm import Session

from app.core.config import Settings, get_settings
from app.core.database import get_db
from app.core.security import (
    GENERIC_AUTH_FAILURE_MESSAGE,
    GENERIC_CSRF_FAILURE_MESSAGE,
    AuthenticationError,
    AuthPersistenceError,
    CsrfValidationError,
    csrf_cookie_delete_kwargs,
    csrf_cookie_kwargs,
    session_cookie_delete_kwargs,
    session_cookie_kwargs,
)
from app.schemas.auth import CurrentUserResponse, LoginRequest, LoginResponse
from app.services.auth_service import AuthService

router = APIRouter(prefix="/auth", tags=["auth"])

_CSRF_HEADER_NAME = "x-csrf-token"


def _generic_auth_error() -> HTTPException:
    return HTTPException(
        status_code=status.HTTP_401_UNAUTHORIZED, detail=GENERIC_AUTH_FAILURE_MESSAGE
    )


def _csrf_error() -> HTTPException:
    return HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=GENERIC_CSRF_FAILURE_MESSAGE)


def _persistence_error() -> HTTPException:
    return HTTPException(
        status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
        detail="Authentication service is temporarily unavailable.",
    )


def _validate_login_origin(request: Request, settings: Settings) -> None:
    """Defense-in-depth for the login endpoint specifically -- login has
    no pre-existing CSRF session token to check (there is no session yet),
    so a browser-originated cross-site login POST is instead rejected by
    an exact Origin match against the configured, non-wildcard
    FRONTEND_ORIGIN. A request with no Origin header at all (a non-browser
    client: curl, server-to-server tooling, or a test) is not rejected by
    this check -- only a *present but mismatched* Origin is."""
    origin = request.headers.get("origin")
    if origin is None:
        return
    if origin != settings.FRONTEND_ORIGIN:
        raise _generic_auth_error()


@router.post("/login", response_model=LoginResponse)
def login(
    payload: LoginRequest,
    request: Request,
    response: Response,
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
) -> LoginResponse:
    _validate_login_origin(request, settings)

    service = AuthService(db, settings=settings)
    try:
        result = service.login(
            username=payload.username,
            password=payload.password,
            user_agent=request.headers.get("user-agent"),
            ip_address=request.client.host if request.client else None,
        )
    except AuthenticationError as exc:
        raise _generic_auth_error() from exc
    except AuthPersistenceError as exc:
        raise _persistence_error() from exc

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
        )
    except AuthenticationError as exc:
        raise _generic_auth_error() from exc
    except CsrfValidationError as exc:
        raise _csrf_error() from exc
    except AuthPersistenceError as exc:
        raise _persistence_error() from exc

    response.delete_cookie(**session_cookie_delete_kwargs(settings))
    response.delete_cookie(**csrf_cookie_delete_kwargs(settings))
    return {"status": "ok"}


@router.get("/me", response_model=CurrentUserResponse)
def read_current_user(
    request: Request,
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
) -> CurrentUserResponse:
    service = AuthService(db, settings=settings)
    raw_session_token = request.cookies.get(settings.AUTH_SESSION_COOKIE_NAME)

    try:
        user = service.get_current_user(raw_session_token=raw_session_token)
    except AuthenticationError as exc:
        raise _generic_auth_error() from exc
    except AuthPersistenceError as exc:
        raise _persistence_error() from exc

    return CurrentUserResponse.model_validate(user)
