import asyncio
import logging
from datetime import date as date_cls
from typing import Awaitable, Callable

import httpx

from app.core.config import Settings, get_settings
from app.core.logging_config import log_event
from app.integrations.firms.exceptions import (
    FirmsConfigurationError,
    FirmsHttpStatusError,
    FirmsRequestError,
    FirmsTimeoutError,
    FirmsValidationError,
)
from app.integrations.firms.models import BoundingBox, ParsedFirmsCsv
from app.integrations.firms.parser import parse_area_csv

logger = logging.getLogger(__name__)

# Note: httpx logs "HTTP Request: GET <full-url> ..." at INFO level by
# default, and the assembled FIRMS request URL embeds FIRMS_MAP_KEY. This
# module never logs the URL itself (see fetch_area_csv below), but that
# httpx-internal logging is a separate leak vector -- silencing it is a
# deliberate, app-wide logging policy applied in
# app/core/logging_config.configure_logging(), not something this module
# changes merely by being imported.
PROVIDER_NAME = "NASA_FIRMS"

# The complete set of FIRMS Area API source identifiers this client
# understands. Distinct from Settings.FIRMS_SOURCES, which is the
# configurable subset a caller (e.g. a future scheduler) enables by
# default -- VIIRS_SNPP_NRT is supported here but not enabled by default.
SUPPORTED_FIRMS_SOURCES: tuple[str, ...] = (
    "VIIRS_NOAA20_NRT",
    "VIIRS_NOAA21_NRT",
    "VIIRS_SNPP_NRT",
)

MIN_DAY_RANGE = 1
MAX_DAY_RANGE = 5

# Only these are treated as transient and worth retrying. Everything else
# (4xx other than 429, non-timeout transport errors) fails immediately.
_RETRYABLE_STATUS_CODES = frozenset({429, 500, 502, 503, 504})
_MAX_ATTEMPTS = 3  # one initial attempt plus two retries

# Deterministic exponential backoff before a retry only -- never before
# the first attempt, never after the final failed attempt. No jitter.
# delay = min(1.0 * 2**retry_index, 8.0), where retry_index starts at 0
# for the delay before the second attempt (the first retry).
_INITIAL_RETRY_DELAY_SECONDS = 1.0
_MAX_RETRY_DELAY_SECONDS = 8.0


def _retry_delay_seconds(retry_index: int) -> float:
    return min(_INITIAL_RETRY_DELAY_SECONDS * (2**retry_index), _MAX_RETRY_DELAY_SECONDS)

_USER_AGENT = "FireWatch-FIRMS-Client/1.0 (+https://github.com/firewatch; wildfire monitoring)"


def parse_firms_sources(raw: str) -> tuple[str, ...]:
    """Split a comma-separated FIRMS_SOURCES setting into a tuple of
    trimmed, non-empty source identifiers. Pure string parsing -- does not
    validate the sources against SUPPORTED_FIRMS_SOURCES; that happens per
    request in FirmsClient.fetch_area_csv."""
    return tuple(part.strip() for part in raw.split(",") if part.strip())


class FirmsClient:
    """Async NASA FIRMS Area CSV client.

    Fetches and parses satellite hotspot detections into
    NormalizedSatelliteDetection objects only. Performs no database
    access, no polygon containment, no deduplication, and no risk
    scoring -- those are later Phase 2 concerns.
    """

    def __init__(
        self,
        settings: Settings | None = None,
        *,
        transport: httpx.AsyncBaseTransport | None = None,
        sleeper: Callable[[float], Awaitable[None]] | None = None,
    ) -> None:
        self._settings = settings or get_settings()
        self._transport = transport
        # Injectable async sleeper -- production defaults to asyncio.sleep;
        # tests inject a fake, non-blocking async callable instead so no
        # automated test ever waits for real.
        self._sleeper = sleeper or asyncio.sleep

    async def fetch_area_csv(
        self,
        *,
        source: str,
        bbox: BoundingBox,
        day_range: int | None = None,
        start_date: date_cls | None = None,
    ) -> ParsedFirmsCsv:
        self._validate_source(source)
        effective_day_range = (
            self._settings.FIRMS_DAY_RANGE if day_range is None else day_range
        )
        self._validate_day_range(effective_day_range)
        map_key = self._require_map_key()

        url = self._build_url(
            map_key=map_key,
            source=source,
            bbox=bbox,
            day_range=effective_day_range,
            start_date=start_date,
        )
        timeout = httpx.Timeout(
            connect=self._settings.FIRMS_TIMEOUT_SECONDS,
            read=self._settings.FIRMS_TIMEOUT_SECONDS,
            write=self._settings.FIRMS_TIMEOUT_SECONDS,
            pool=self._settings.FIRMS_TIMEOUT_SECONDS,
        )

        # Deliberately logs only the non-sensitive request parameters --
        # never the assembled url, which embeds FIRMS_MAP_KEY.
        logger.info(
            "Requesting FIRMS area CSV (source=%s, day_range=%s)",
            source,
            effective_day_range,
        )

        response = await self._send_with_retry(url=url, timeout=timeout)
        self._raise_for_status(response)
        return parse_area_csv(response.text, provider=PROVIDER_NAME, source_dataset=source)

    async def _send_with_retry(self, *, url: str, timeout: httpx.Timeout) -> httpx.Response:
        async with httpx.AsyncClient(
            transport=self._transport, timeout=timeout, headers={"User-Agent": _USER_AGENT}
        ) as client:
            retry_index = 0
            for attempt in range(1, _MAX_ATTEMPTS + 1):
                try:
                    response = await client.get(url)
                except httpx.TimeoutException as exc:
                    if attempt == _MAX_ATTEMPTS:
                        raise FirmsTimeoutError(
                            f"FIRMS request timed out after {attempt} attempt(s)"
                        ) from exc
                    await self._wait_before_retry(retry_index)
                    retry_index += 1
                    continue
                except httpx.TransportError as exc:
                    # Non-timeout transport failures (connection refused,
                    # DNS failure, ...) are not retried -- only timeout and
                    # the retryable HTTP statuses below are.
                    raise FirmsRequestError(
                        f"FIRMS request failed: {type(exc).__name__}"
                    ) from exc

                if response.status_code in _RETRYABLE_STATUS_CODES and attempt < _MAX_ATTEMPTS:
                    await self._wait_before_retry(retry_index)
                    retry_index += 1
                    continue
                return response

        # Unreachable: the loop above always either returns or raises.
        raise FirmsRequestError("FIRMS request failed")

    async def _wait_before_retry(self, retry_index: int) -> None:
        """Waits the deterministic backoff delay before a retry -- called
        only from the two retry points above, never before the first
        attempt and never after the final failed attempt. Uses the
        injectable async sleeper (never a blocking time.sleep()), and
        logs a fixed, safe event via the existing Phase 6.1C structured
        logging helper -- never the request URL, the FIRMS key, or any
        exception text. A real asyncio.CancelledError raised while
        awaiting the sleeper is never caught here, so cancellation is
        never converted into a retry."""
        delay_seconds = _retry_delay_seconds(retry_index)
        log_event(
            logger,
            "firms.request.retry_scheduled",
            "FIRMS request retry scheduled",
            duration_ms=round(delay_seconds * 1000, 3),
        )
        await self._sleeper(delay_seconds)

    def _raise_for_status(self, response: httpx.Response) -> None:
        # Deliberately not httpx.Response.raise_for_status(): its default
        # message includes the full request URL, which embeds
        # FIRMS_MAP_KEY. Only the status code is safe to surface.
        if response.status_code >= 400:
            raise FirmsHttpStatusError(
                f"FIRMS returned HTTP {response.status_code}",
                status_code=response.status_code,
            )

    def _validate_source(self, source: str) -> None:
        if source not in SUPPORTED_FIRMS_SOURCES:
            raise FirmsValidationError(f"unsupported FIRMS source: {source!r}")

    def _validate_day_range(self, day_range: int) -> None:
        if not (MIN_DAY_RANGE <= day_range <= MAX_DAY_RANGE):
            raise FirmsValidationError(
                f"day_range must be between {MIN_DAY_RANGE} and {MAX_DAY_RANGE}, "
                f"got {day_range}"
            )

    def _require_map_key(self) -> str:
        # Only checked at request time, never at import time or client
        # construction -- see app/core/config.py.
        map_key = self._settings.FIRMS_MAP_KEY
        if not map_key:
            raise FirmsConfigurationError(
                "FIRMS_MAP_KEY is not configured; set it before making FIRMS requests"
            )
        return map_key

    def _build_url(
        self,
        *,
        map_key: str,
        source: str,
        bbox: BoundingBox,
        day_range: int,
        start_date: date_cls | None,
    ) -> str:
        segments = [
            self._settings.FIRMS_API_BASE_URL.rstrip("/"),
            map_key,
            source,
            bbox.to_firms_param(),
            str(day_range),
        ]
        if start_date is not None:
            segments.append(start_date.isoformat())
        return "/".join(segments)
