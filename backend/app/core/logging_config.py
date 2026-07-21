import logging


def configure_logging(level: int = logging.INFO) -> None:
    logging.basicConfig(
        level=level,
        format="%(asctime)s %(levelname)-8s %(name)s: %(message)s",
    )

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
