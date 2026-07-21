class FirmsError(Exception):
    """Base class for all NASA FIRMS integration errors.

    Every message raised anywhere in app.integrations.firms is guaranteed
    not to contain FIRMS_MAP_KEY or a full request URL -- see
    app/integrations/firms/client.py, which never passes the raw key, the
    assembled request URL, or an unfiltered httpx exception into any
    message constructed here.
    """


class FirmsConfigurationError(FirmsError):
    """Raised when a FIRMS request is attempted without valid configuration
    (e.g. FIRMS_MAP_KEY is unset). Never raised merely from importing this
    package or constructing a FirmsClient -- only when a request is made."""


class FirmsValidationError(FirmsError):
    """Raised for invalid caller-supplied request parameters: an
    unsupported source identifier or a day range outside 1-5. Bounding-box
    validation happens earlier, in BoundingBox itself (see models.py)."""


class FirmsRequestError(FirmsError):
    """Raised when the HTTP request to FIRMS could not be completed
    (connection failure, non-timeout transport error, or retries
    exhausted)."""


class FirmsTimeoutError(FirmsRequestError):
    """Raised when a FIRMS request exceeded its configured timeout on
    every attempt."""


class FirmsHttpStatusError(FirmsRequestError):
    """Raised when FIRMS returns a non-success HTTP status. Carries only
    the numeric status code -- never the response body or request URL,
    either of which could otherwise leak into logs or error reports."""

    def __init__(self, message: str, *, status_code: int) -> None:
        super().__init__(message)
        self.status_code = status_code


class FirmsCsvFormatError(FirmsError):
    """Raised when a response body cannot be parsed as a FIRMS Area CSV at
    all: missing required columns, or content that is not CSV (an HTML or
    JSON error page). Per-row data problems do not raise this -- see
    parser.py, which skips and records individually invalid rows instead
    of failing the whole parse."""
