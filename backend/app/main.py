import logging
import time

from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware

from app.api.router import api_router
from app.core.config import get_settings
from app.core.logging_config import (
    bind_request_id,
    configure_logging,
    generate_request_id,
    log_event,
    log_safe_exception,
    reset_request_id,
)

settings = get_settings()

app = FastAPI(title=settings.APP_NAME)

app.add_middleware(
    CORSMiddleware,
    allow_origins=[settings.FRONTEND_ORIGIN],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

app.include_router(api_router, prefix=settings.API_PREFIX)

_REQUEST_ID_HEADER = "X-Request-ID"
_UNKNOWN_ROUTE = "<unmatched>"

_request_logger = logging.getLogger(__name__)


def _route_template(request: Request) -> str:
    """The framework's matched route template (e.g. "/api/items/{item_id}"),
    never the raw request path with its actual parameter values -- see
    Starlette's Router.app(), which stores the matched APIRoute on
    request.scope["route"] before the endpoint runs. Falls back to a
    fixed safe placeholder when no route matched (e.g. a 404)."""
    route = request.scope.get("route")
    path = getattr(route, "path", None)
    return path if path else _UNKNOWN_ROUTE


@app.middleware("http")
async def _observability_middleware(request: Request, call_next):
    """Phase 6.1C -- Request-ID correlation, request-completion/latency
    logging, and safe escaping-exception logging for every HTTP request.

    configure_logging() is called here (idempotently, never as an
    import-time side effect of merely importing this module) so the root
    logger is guaranteed configured by the time any request-driven log
    record is emitted, whether the app is served for real or exercised
    through FastAPI's TestClient (which does not run FastAPI's startup
    event for a bare `TestClient(app)` used without a `with` block --
    the convention every existing test file in this repository uses)."""
    configure_logging()

    request_id = generate_request_id()
    token = bind_request_id(request_id)
    request.state.request_id = request_id
    started_at = time.monotonic()
    try:
        try:
            response = await call_next(request)
        except Exception as exc:
            duration_ms = (time.monotonic() - started_at) * 1000
            log_safe_exception(
                _request_logger,
                "request.failed",
                exc,
                method=request.method,
                route=_route_template(request),
                duration_ms=round(duration_ms, 3),
            )
            raise

        duration_ms = (time.monotonic() - started_at) * 1000
        response.headers[_REQUEST_ID_HEADER] = request_id
        level = logging.ERROR if response.status_code >= 500 else logging.INFO
        log_event(
            _request_logger,
            "request.completed",
            "request completed",
            level=level,
            method=request.method,
            route=_route_template(request),
            status_code=response.status_code,
            duration_ms=round(duration_ms, 3),
        )
        return response
    finally:
        reset_request_id(token)


@app.get("/health")
def health() -> dict:
    return {"status": "ok", "app": settings.APP_NAME}
