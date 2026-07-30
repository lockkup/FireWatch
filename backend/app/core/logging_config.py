import contextvars
import json
import logging
import os
import secrets
import traceback
from datetime import datetime, timezone

# ---- Phase 6.1C -- Safe Server-Side Observability Foundation --------------
#
# This module owns three related things:
#
# 1. configure_logging() -- idempotent, stdlib-only setup that makes the
#    root logger emit one structured JSON object per physical line.
# 2. Request-ID context (generate_request_id()/bind_request_id()/
#    reset_request_id()/get_request_id()) -- a contextvars-based value
#    available to every log record produced during one HTTP request's
#    async execution, without threading it through every function call.
# 3. log_event()/log_safe_exception() -- the two reusable, bounded-schema
#    logging entry points every new observability call site (the
#    middleware in app/main.py, and any qualifying exception boundary)
#    must go through, so no new call site can accidentally emit an
#    arbitrary LogRecord attribute, a raw exception message, or raw
#    request/response data.

# ---- request-ID context (Phase 6.1C section H) -----------------------------
#
# Server-owned only: a client-supplied X-Request-ID is never read, never
# echoed, and never influences this value in any way. Trusted-proxy/edge
# request-ID adoption is explicitly deferred to Phase 6.1E.

_REQUEST_ID_CTXVAR: contextvars.ContextVar[str | None] = contextvars.ContextVar(
    "firewatch_request_id", default=None
)

# Used only when a log record is emitted outside any active request
# context (e.g. a worker process, or application code running before/
# after a request) -- never a real request's identifier.
_FALLBACK_REQUEST_ID = "0" * 32


def generate_request_id() -> str:
    """A fresh, server-owned, cryptographically random 32-character
    lowercase hexadecimal request ID -- never derived from user input, a
    session identifier, a cookie, a CSRF token, a client IP, a user ID, an
    alert ID, database data, or a timestamp."""
    return secrets.token_hex(16)


def bind_request_id(request_id: str) -> contextvars.Token:
    """Activates request_id for the current async context. Returns the
    token reset_request_id() needs to restore the previous value --
    callers (see app/main.py's observability middleware) must always
    reset it in a `finally` block so one request's ID can never leak into
    another."""
    return _REQUEST_ID_CTXVAR.set(request_id)


def reset_request_id(token: contextvars.Token) -> None:
    _REQUEST_ID_CTXVAR.reset(token)


def get_request_id() -> str:
    """The active request ID for the current async context, or the safe
    fixed fallback when called outside request handling."""
    return _REQUEST_ID_CTXVAR.get() or _FALLBACK_REQUEST_ID


# ---- structured JSON formatter (Phase 6.1C section G) ----------------------

# The complete, closed set of optional fields a log record may carry.
# Anything else on a LogRecord (including the many attributes Python's
# logging module attaches automatically, e.g. pathname/filename/process/
# thread/args) is deliberately never serialized -- only these explicitly
# approved names, and only when actually provided by the call site.
_ALLOWED_OPTIONAL_FIELDS = frozenset(
    {"method", "route", "status_code", "duration_ms", "exception_type", "stack_frames"}
)

_FORMAT_FAILURE_EVENT = "logging.format_failed"
_FORMAT_FAILURE_MESSAGE = "log formatting failed"


class _StructuredJsonFormatter(logging.Formatter):
    """Renders every LogRecord as exactly one JSON object per physical
    line, using only a stable, bounded schema -- never
    LogRecord.__dict__'s full contents, never an unknown extra, and never
    raising (a failure while building or serializing the payload falls
    back to a minimal, still-safe JSON object rather than propagating)."""

    def format(self, record: logging.LogRecord) -> str:
        try:
            payload = {
                "timestamp": datetime.fromtimestamp(record.created, tz=timezone.utc).isoformat(),
                "level": record.levelname,
                "logger": record.name,
                "event": getattr(record, "event", None) or record.name,
                "message": record.getMessage(),
                "request_id": get_request_id(),
            }
            for field in _ALLOWED_OPTIONAL_FIELDS:
                value = getattr(record, field, None)
                if value is not None:
                    payload[field] = value
            return json.dumps(payload, default=str)
        except Exception:
            return json.dumps(
                {
                    "timestamp": datetime.now(timezone.utc).isoformat(),
                    "level": "ERROR",
                    "logger": "app.core.logging_config",
                    "event": _FORMAT_FAILURE_EVENT,
                    "message": _FORMAT_FAILURE_MESSAGE,
                    "request_id": get_request_id(),
                }
            )


# Marks a handler this module itself installed, so configure_logging()
# can detect "have I already configured the root logger?" without being
# fooled by an unrelated handler another part of the process (or pytest's
# own log-capture plumbing) may have already attached to the root logger.
_HANDLER_MARKER_ATTR = "_firewatch_structured_handler"


def configure_logging(level: int = logging.INFO) -> None:
    root = logging.getLogger()
    if not any(getattr(handler, _HANDLER_MARKER_ATTR, False) for handler in root.handlers):
        handler = logging.StreamHandler()
        handler.setFormatter(_StructuredJsonFormatter())
        setattr(handler, _HANDLER_MARKER_ATTR, True)
        root.addHandler(handler)
        root.setLevel(level)

    # httpx logs "HTTP Request: GET <full-url> ..." at INFO level by
    # default. Any httpx-based provider client (NASA FIRMS today -- see
    # app/integrations/firms/client.py -- and potentially others later,
    # e.g. a future weather provider) may embed a secret such as an API
    # key in its request URL, so this deliberate, app-wide policy raises
    # both loggers' thresholds to WARNING. It lives here, as part of the
    # app's own logging configuration, rather than as a side effect of
    # importing any one provider module. WARNING and above (connection
    # failures, etc.) still surface normally -- only the per-request
    # INFO/DEBUG request-line logging is suppressed.
    logging.getLogger("httpx").setLevel(logging.WARNING)
    logging.getLogger("httpcore").setLevel(logging.WARNING)


# ---- reusable structured-event helpers (Phase 6.1C sections G/I) ----------


def log_event(logger: logging.Logger, event: str, message: str, *, level: int = logging.INFO, **fields) -> None:
    """The one reusable entry point for a structured, non-exception
    observability event (e.g. app/main.py's `request.completed`).
    `message` must always be a fixed, safe literal -- never raw request
    data or interpolated exception text. Only names in
    _ALLOWED_OPTIONAL_FIELDS are attached to the record; anything else
    passed in `fields` is silently dropped rather than risking an
    unapproved value reaching the formatter. Never raises -- a failure
    here must never replace or interrupt the caller's own behavior."""
    extra = {"event": event}
    for key, value in fields.items():
        if key in _ALLOWED_OPTIONAL_FIELDS and value is not None:
            extra[key] = value
    try:
        logger.log(level, message, extra=extra)
    except Exception:
        pass


_MAX_STACK_FRAMES = 20
_SAFE_EXCEPTION_MESSAGE = "unexpected exception"


def _safe_stack_frames(exc: BaseException) -> list[dict]:
    """A bounded, sanitized stack-frame summary derived only from the
    traceback object: at most 20 frames, each carrying only a safe
    basename (never an absolute directory path), a function name, and a
    line number -- never source-code text, never local variables. Returns
    an empty list safely (never raises) when there is no traceback or
    summarization itself fails."""
    try:
        tb = exc.__traceback__
        if tb is None:
            return []
        # lookup_lines=False means the traceback module never opens the
        # source file to read the line text -- the frame's `.line` stays
        # None, and this function never includes it regardless.
        summary = traceback.StackSummary.extract(traceback.walk_tb(tb), lookup_lines=False)
        frames = []
        for frame in list(summary)[:_MAX_STACK_FRAMES]:
            filename = frame.filename or "<unknown>"
            frames.append(
                {
                    "module": os.path.basename(filename),
                    "function": frame.name,
                    "line": frame.lineno,
                }
            )
        return frames
    except Exception:
        return []


def log_safe_exception(logger: logging.Logger, event: str, exc: BaseException, **safe_fields) -> None:
    """The one reusable entry point for logging a caught or escaping
    exception safely. Emits exactly one ERROR-level structured record
    containing the exception's class name, a bounded/sanitized
    stack-frame summary, the active request ID, and only the explicitly
    approved metadata in `safe_fields` -- never the exception's own
    message, `str()`, or `repr()`, never `exc_info`, and never the raw
    exception object itself.

    Never raises, and never masks the original application exception: if
    building the safe summary fails, this falls back to the exception's
    class name (or a fixed placeholder if even that is unavailable) and
    an empty stack-frame list; if the logging call itself fails, the
    failure is swallowed rather than propagated. Callers remain
    responsible for their own re-raise/response behavior around this
    call -- this function only ever logs, it never affects control
    flow."""
    try:
        exception_type = type(exc).__name__
    except Exception:
        exception_type = "UnknownException"

    stack_frames = _safe_stack_frames(exc)

    fields = dict(safe_fields)
    fields["exception_type"] = exception_type
    fields["stack_frames"] = stack_frames

    try:
        log_event(logger, event, _SAFE_EXCEPTION_MESSAGE, level=logging.ERROR, **fields)
    except Exception:
        pass
