import asyncio
import logging
from datetime import date

import httpx
import pytest

from app.core.config import Settings
from app.core.logging_config import configure_logging
from app.integrations.firms.client import (
    MAX_DAY_RANGE,
    MIN_DAY_RANGE,
    SUPPORTED_FIRMS_SOURCES,
    FirmsClient,
)
from app.integrations.firms.exceptions import (
    FirmsConfigurationError,
    FirmsHttpStatusError,
    FirmsRequestError,
    FirmsTimeoutError,
    FirmsValidationError,
)
from app.integrations.firms.models import BoundingBox

# ---- Client tests only. Every test below injects an httpx.MockTransport
# (or omits one only when no request should ever be attempted), so no
# automated test in this file makes a real network request. A fixed dummy
# key is used throughout -- never a real FIRMS_MAP_KEY.

DUMMY_MAP_KEY = "dummy-test-map-key-not-real"

VALID_BBOX = BoundingBox(west=100.0, south=18.0, east=101.0, north=19.0)

VALID_CSV_BODY = (
    "latitude,longitude,bright_ti4,scan,track,acq_date,acq_time,satellite,"
    "instrument,confidence,version,bright_ti5,frp,daynight\n"
    "19.5,101.1,330.0,0.4,0.4,2026-01-01,530,N20,VIIRS,n,2.0NRT,290.0,10.0,D\n"
)


def _settings(**overrides) -> Settings:
    defaults: dict = dict(
        FIRMS_API_BASE_URL="https://firms.example.test/api/area/csv",
        FIRMS_MAP_KEY=DUMMY_MAP_KEY,
        FIRMS_DAY_RANGE=1,
        FIRMS_TIMEOUT_SECONDS=0.5,
    )
    defaults.update(overrides)
    return Settings(**defaults)


class _FakeAsyncSleeper:
    """Records each requested delay without ever actually waiting --
    injected as FirmsClient's sleeper by _client_with() below so no
    existing test in this file incurs a real retry-backoff delay now
    that FirmsClient waits between retries (Phase 6.1D)."""

    def __init__(self) -> None:
        self.calls: list[float] = []

    async def __call__(self, seconds: float) -> None:
        self.calls.append(seconds)


class _RecordingTransport:
    """MockTransport-style handler that stores each request's URL (as a
    dummy-key URL, kept only in test-process memory -- never printed or
    logged) and returns one canned response per call."""

    def __init__(self, responses):
        self._responses = list(responses)
        self.requests: list[httpx.Request] = []

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        index = min(len(self.requests), len(self._responses)) - 1
        outcome = self._responses[index]
        if isinstance(outcome, BaseException):
            raise outcome
        return outcome

    @property
    def call_count(self) -> int:
        return len(self.requests)


def _client_with(responses, *, settings: Settings | None = None) -> tuple[FirmsClient, _RecordingTransport]:
    recorder = _RecordingTransport(responses)
    transport = httpx.MockTransport(recorder)
    client = FirmsClient(settings or _settings(), transport=transport, sleeper=_FakeAsyncSleeper())
    return client, recorder


def test_fetch_area_csv_succeeds_with_valid_response():
    client, recorder = _client_with([httpx.Response(200, text=VALID_CSV_BODY)])

    result = asyncio.run(
        client.fetch_area_csv(source="VIIRS_NOAA20_NRT", bbox=VALID_BBOX, day_range=1)
    )

    assert recorder.call_count == 1
    assert len(result.detections) == 1
    assert result.detections[0].source_dataset == "VIIRS_NOAA20_NRT"


def test_map_key_is_required_only_at_request_time():
    # Constructing the client (and even importing this whole package) must
    # not require a key -- only actually calling fetch_area_csv does.
    settings = _settings(FIRMS_MAP_KEY="")
    client = FirmsClient(settings, transport=httpx.MockTransport(lambda request: httpx.Response(200)))

    with pytest.raises(FirmsConfigurationError):
        asyncio.run(client.fetch_area_csv(source="VIIRS_NOAA20_NRT", bbox=VALID_BBOX, day_range=1))


@pytest.mark.parametrize("day_range", [0, -1, MAX_DAY_RANGE + 1, 10])
def test_invalid_day_range_is_rejected(day_range):
    client, recorder = _client_with([httpx.Response(200, text=VALID_CSV_BODY)])

    with pytest.raises(FirmsValidationError):
        asyncio.run(
            client.fetch_area_csv(source="VIIRS_NOAA20_NRT", bbox=VALID_BBOX, day_range=day_range)
        )

    # A validation failure must not have made any HTTP request at all.
    assert recorder.call_count == 0


@pytest.mark.parametrize("day_range", [MIN_DAY_RANGE, MAX_DAY_RANGE])
def test_boundary_day_ranges_are_accepted(day_range):
    client, recorder = _client_with([httpx.Response(200, text=VALID_CSV_BODY)])

    asyncio.run(
        client.fetch_area_csv(source="VIIRS_NOAA20_NRT", bbox=VALID_BBOX, day_range=day_range)
    )

    assert recorder.call_count == 1


def test_unsupported_source_is_rejected():
    client, recorder = _client_with([httpx.Response(200, text=VALID_CSV_BODY)])

    with pytest.raises(FirmsValidationError):
        asyncio.run(
            client.fetch_area_csv(source="MODIS_NRT", bbox=VALID_BBOX, day_range=1)
        )

    assert recorder.call_count == 0


@pytest.mark.parametrize("source", SUPPORTED_FIRMS_SOURCES)
def test_all_supported_sources_are_accepted(source):
    client, recorder = _client_with([httpx.Response(200, text=VALID_CSV_BODY)])

    asyncio.run(client.fetch_area_csv(source=source, bbox=VALID_BBOX, day_range=1))

    assert recorder.call_count == 1


def test_optional_start_date_is_serialized_correctly():
    client, recorder = _client_with([httpx.Response(200, text=VALID_CSV_BODY)])

    asyncio.run(
        client.fetch_area_csv(
            source="VIIRS_NOAA20_NRT",
            bbox=VALID_BBOX,
            day_range=1,
            start_date=date(2026, 3, 14),
        )
    )

    assert recorder.call_count == 1
    requested_url = str(recorder.requests[0].url)
    assert requested_url.endswith("/2026-03-14")
    assert VALID_BBOX.to_firms_param() in requested_url


def test_no_start_date_omits_date_segment():
    client, recorder = _client_with([httpx.Response(200, text=VALID_CSV_BODY)])

    asyncio.run(client.fetch_area_csv(source="VIIRS_NOAA20_NRT", bbox=VALID_BBOX, day_range=1))

    requested_url = str(recorder.requests[0].url)
    assert requested_url.endswith(f"/{1}")


def test_bounding_box_is_serialized_as_west_south_east_north():
    client, recorder = _client_with([httpx.Response(200, text=VALID_CSV_BODY)])

    asyncio.run(client.fetch_area_csv(source="VIIRS_NOAA20_NRT", bbox=VALID_BBOX, day_range=1))

    requested_url = str(recorder.requests[0].url)
    assert "100.0,18.0,101.0,19.0" in requested_url


def test_sends_identifiable_user_agent():
    client, recorder = _client_with([httpx.Response(200, text=VALID_CSV_BODY)])

    asyncio.run(client.fetch_area_csv(source="VIIRS_NOAA20_NRT", bbox=VALID_BBOX, day_range=1))

    user_agent = recorder.requests[0].headers.get("user-agent", "")
    assert "FireWatch" in user_agent
    assert DUMMY_MAP_KEY not in user_agent


def test_http_timeout_raises_firms_timeout_error():
    timeout_exc = httpx.ReadTimeout("simulated timeout")
    client, recorder = _client_with([timeout_exc, timeout_exc, timeout_exc])

    with pytest.raises(FirmsTimeoutError) as excinfo:
        asyncio.run(client.fetch_area_csv(source="VIIRS_NOAA20_NRT", bbox=VALID_BBOX, day_range=1))

    assert recorder.call_count == 3  # retried up to the fixed attempt limit
    assert DUMMY_MAP_KEY not in str(excinfo.value)


def test_timeout_then_success_recovers_within_retry_limit():
    timeout_exc = httpx.ReadTimeout("simulated timeout")
    client, recorder = _client_with([timeout_exc, httpx.Response(200, text=VALID_CSV_BODY)])

    result = asyncio.run(
        client.fetch_area_csv(source="VIIRS_NOAA20_NRT", bbox=VALID_BBOX, day_range=1)
    )

    assert recorder.call_count == 2
    assert len(result.detections) == 1


@pytest.mark.parametrize("status_code", [500, 502, 503, 504, 429])
def test_retryable_status_then_success_recovers(status_code):
    client, recorder = _client_with(
        [httpx.Response(status_code), httpx.Response(200, text=VALID_CSV_BODY)]
    )

    result = asyncio.run(
        client.fetch_area_csv(source="VIIRS_NOAA20_NRT", bbox=VALID_BBOX, day_range=1)
    )

    assert recorder.call_count == 2
    assert len(result.detections) == 1


def test_retryable_status_exhausts_retries_and_raises_safely():
    client, recorder = _client_with([httpx.Response(503)] * 5)

    with pytest.raises(FirmsHttpStatusError) as excinfo:
        asyncio.run(client.fetch_area_csv(source="VIIRS_NOAA20_NRT", bbox=VALID_BBOX, day_range=1))

    assert recorder.call_count == 3  # fixed attempt limit, not unbounded
    assert excinfo.value.status_code == 503
    assert DUMMY_MAP_KEY not in str(excinfo.value)


@pytest.mark.parametrize("status_code", [401, 403])
def test_authentication_failures_are_not_retried(status_code):
    client, recorder = _client_with([httpx.Response(status_code)])

    with pytest.raises(FirmsHttpStatusError) as excinfo:
        asyncio.run(client.fetch_area_csv(source="VIIRS_NOAA20_NRT", bbox=VALID_BBOX, day_range=1))

    assert recorder.call_count == 1
    assert excinfo.value.status_code == status_code
    assert DUMMY_MAP_KEY not in str(excinfo.value)


def test_non_retryable_client_error_is_not_retried():
    client, recorder = _client_with([httpx.Response(404)])

    with pytest.raises(FirmsHttpStatusError):
        asyncio.run(client.fetch_area_csv(source="VIIRS_NOAA20_NRT", bbox=VALID_BBOX, day_range=1))

    assert recorder.call_count == 1


def test_non_timeout_transport_error_is_not_retried():
    connect_error = httpx.ConnectError("simulated connection refused")
    client, recorder = _client_with([connect_error, httpx.Response(200, text=VALID_CSV_BODY)])

    with pytest.raises(FirmsRequestError):
        asyncio.run(client.fetch_area_csv(source="VIIRS_NOAA20_NRT", bbox=VALID_BBOX, day_range=1))

    assert recorder.call_count == 1  # no retry attempted


def test_http_error_status_becomes_safe_firms_exception():
    client, recorder = _client_with([httpx.Response(404)])

    with pytest.raises(FirmsHttpStatusError) as excinfo:
        asyncio.run(client.fetch_area_csv(source="VIIRS_NOAA20_NRT", bbox=VALID_BBOX, day_range=1))

    assert excinfo.value.status_code == 404
    assert "404" in str(excinfo.value)


def test_map_key_never_appears_in_any_exception_text():
    scenarios = [
        [httpx.Response(401)],
        [httpx.Response(503)] * 5,
        [httpx.ReadTimeout("timeout")] * 5,
        [httpx.ConnectError("refused")],
    ]

    for responses in scenarios:
        client, _ = _client_with(responses)
        with pytest.raises(Exception) as excinfo:
            asyncio.run(
                client.fetch_area_csv(source="VIIRS_NOAA20_NRT", bbox=VALID_BBOX, day_range=1)
            )
        assert DUMMY_MAP_KEY not in str(excinfo.value)


def test_full_request_url_is_never_logged(caplog):
    # The httpx/httpcore INFO-request-log suppression is now an app-wide
    # policy applied by configure_logging() (see test_logging_config.py),
    # not an automatic side effect of importing this client -- apply it
    # here the same way a real app startup would, then confirm no leak.
    configure_logging()
    client, _ = _client_with([httpx.Response(200, text=VALID_CSV_BODY)])

    with caplog.at_level(logging.DEBUG):
        asyncio.run(
            client.fetch_area_csv(source="VIIRS_NOAA20_NRT", bbox=VALID_BBOX, day_range=1)
        )

    assert DUMMY_MAP_KEY not in caplog.text
    assert "firms.example.test" not in caplog.text


def test_full_request_url_is_never_logged_on_error(caplog):
    configure_logging()
    client, _ = _client_with([httpx.Response(401)])

    with caplog.at_level(logging.DEBUG):
        with pytest.raises(FirmsHttpStatusError):
            asyncio.run(
                client.fetch_area_csv(source="VIIRS_NOAA20_NRT", bbox=VALID_BBOX, day_range=1)
            )

    assert DUMMY_MAP_KEY not in caplog.text
    assert "firms.example.test" not in caplog.text


def test_own_client_logger_never_includes_url_regardless_of_global_policy(caplog):
    # Independent of whether configure_logging() has been applied anywhere
    # in the process: this module's own logger.info() call (see
    # fetch_area_csv) must never include the assembled URL or map key.
    # Scoped to only this module's own logger name, so httpx's/httpcore's
    # internal logging (a separate concern, covered by the tests above and
    # by test_logging_config.py) cannot mask a real regression here.
    client, _ = _client_with([httpx.Response(200, text=VALID_CSV_BODY)])

    with caplog.at_level(logging.DEBUG, logger="app.integrations.firms.client"):
        asyncio.run(
            client.fetch_area_csv(source="VIIRS_NOAA20_NRT", bbox=VALID_BBOX, day_range=1)
        )

    own_records = [r for r in caplog.records if r.name == "app.integrations.firms.client"]
    assert own_records
    for record in own_records:
        message = record.getMessage()
        assert DUMMY_MAP_KEY not in message
        assert "firms.example.test" not in message


# ---- Exact Area API URL contract tests. NASA FIRMS documents the Area
# CSV endpoint path as:
#   /api/area/csv/[MAP_KEY]/[SOURCE]/[WEST,SOUTH,EAST,NORTH]/[DAY_RANGE]
#   /api/area/csv/[MAP_KEY]/[SOURCE]/[WEST,SOUTH,EAST,NORTH]/[DAY_RANGE]/[YYYY-MM-DD]
# These assert the complete built URL against that documented contract
# with exact string equality (verified against real httpx URL
# round-tripping, not just substring/endswith checks). Only a dummy key
# is ever used, via httpx.MockTransport -- no real network request.

_CONTRACT_BASE_URL = "https://firms.modaps.eosdis.nasa.gov/api/area/csv"
_CONTRACT_MAP_KEY = "DUMMY_KEY"
_CONTRACT_BBOX = BoundingBox(west=100.0, south=18.0, east=101.0, north=19.0)


def _contract_settings(**overrides) -> Settings:
    defaults: dict = dict(
        FIRMS_API_BASE_URL=_CONTRACT_BASE_URL,
        FIRMS_MAP_KEY=_CONTRACT_MAP_KEY,
        FIRMS_DAY_RANGE=1,
        FIRMS_TIMEOUT_SECONDS=0.5,
    )
    defaults.update(overrides)
    return Settings(**defaults)


def test_exact_url_without_start_date():
    client, recorder = _client_with(
        [httpx.Response(200, text=VALID_CSV_BODY)], settings=_contract_settings()
    )

    asyncio.run(client.fetch_area_csv(source="VIIRS_NOAA20_NRT", bbox=_CONTRACT_BBOX, day_range=1))

    expected = (
        "https://firms.modaps.eosdis.nasa.gov/api/area/csv/"
        "DUMMY_KEY/VIIRS_NOAA20_NRT/100.0,18.0,101.0,19.0/1"
    )
    assert str(recorder.requests[0].url) == expected


def test_exact_url_with_start_date():
    client, recorder = _client_with(
        [httpx.Response(200, text=VALID_CSV_BODY)], settings=_contract_settings()
    )

    asyncio.run(
        client.fetch_area_csv(
            source="VIIRS_NOAA20_NRT",
            bbox=_CONTRACT_BBOX,
            day_range=1,
            start_date=date(2026, 3, 14),
        )
    )

    expected = (
        "https://firms.modaps.eosdis.nasa.gov/api/area/csv/"
        "DUMMY_KEY/VIIRS_NOAA20_NRT/100.0,18.0,101.0,19.0/1/2026-03-14"
    )
    assert str(recorder.requests[0].url) == expected


def test_trailing_slash_base_url_does_not_produce_double_slash():
    client, recorder = _client_with(
        [httpx.Response(200, text=VALID_CSV_BODY)],
        settings=_contract_settings(FIRMS_API_BASE_URL=_CONTRACT_BASE_URL + "/"),
    )

    asyncio.run(client.fetch_area_csv(source="VIIRS_NOAA20_NRT", bbox=_CONTRACT_BBOX, day_range=1))

    requested_url = str(recorder.requests[0].url)
    assert "//DUMMY_KEY" not in requested_url  # only the scheme's "//" is allowed
    assert requested_url == (
        "https://firms.modaps.eosdis.nasa.gov/api/area/csv/"
        "DUMMY_KEY/VIIRS_NOAA20_NRT/100.0,18.0,101.0,19.0/1"
    )


def test_map_key_appears_immediately_after_csv_segment():
    client, recorder = _client_with(
        [httpx.Response(200, text=VALID_CSV_BODY)], settings=_contract_settings()
    )

    asyncio.run(client.fetch_area_csv(source="VIIRS_NOAA20_NRT", bbox=_CONTRACT_BBOX, day_range=1))

    path_segments = str(recorder.requests[0].url).split("/")
    csv_index = path_segments.index("csv")
    assert path_segments[csv_index + 1] == _CONTRACT_MAP_KEY


def test_source_appears_immediately_after_map_key():
    client, recorder = _client_with(
        [httpx.Response(200, text=VALID_CSV_BODY)], settings=_contract_settings()
    )

    asyncio.run(client.fetch_area_csv(source="VIIRS_NOAA21_NRT", bbox=_CONTRACT_BBOX, day_range=1))

    path_segments = str(recorder.requests[0].url).split("/")
    key_index = path_segments.index(_CONTRACT_MAP_KEY)
    assert path_segments[key_index + 1] == "VIIRS_NOAA21_NRT"


def test_bounding_box_appears_immediately_after_source():
    client, recorder = _client_with(
        [httpx.Response(200, text=VALID_CSV_BODY)], settings=_contract_settings()
    )

    asyncio.run(client.fetch_area_csv(source="VIIRS_NOAA20_NRT", bbox=_CONTRACT_BBOX, day_range=1))

    path_segments = str(recorder.requests[0].url).split("/")
    source_index = path_segments.index("VIIRS_NOAA20_NRT")
    assert path_segments[source_index + 1] == "100.0,18.0,101.0,19.0"


def test_day_range_appears_immediately_after_bounding_box():
    client, recorder = _client_with(
        [httpx.Response(200, text=VALID_CSV_BODY)], settings=_contract_settings()
    )

    asyncio.run(client.fetch_area_csv(source="VIIRS_NOAA20_NRT", bbox=_CONTRACT_BBOX, day_range=3))

    path_segments = str(recorder.requests[0].url).split("/")
    bbox_index = path_segments.index("100.0,18.0,101.0,19.0")
    assert path_segments[bbox_index + 1] == "3"


def test_optional_date_appears_last():
    client, recorder = _client_with(
        [httpx.Response(200, text=VALID_CSV_BODY)], settings=_contract_settings()
    )

    asyncio.run(
        client.fetch_area_csv(
            source="VIIRS_NOAA20_NRT",
            bbox=_CONTRACT_BBOX,
            day_range=1,
            start_date=date(2026, 3, 14),
        )
    )

    path_segments = str(recorder.requests[0].url).split("/")
    assert path_segments[-1] == "2026-03-14"


def test_negative_coordinates_preserve_commas_and_signs_in_url():
    negative_bbox = BoundingBox(west=-100.5, south=-18.25, east=-90.0, north=-10.0)
    client, recorder = _client_with(
        [httpx.Response(200, text=VALID_CSV_BODY)], settings=_contract_settings()
    )

    asyncio.run(client.fetch_area_csv(source="VIIRS_NOAA20_NRT", bbox=negative_bbox, day_range=1))

    expected = (
        "https://firms.modaps.eosdis.nasa.gov/api/area/csv/"
        "DUMMY_KEY/VIIRS_NOAA20_NRT/-100.5,-18.25,-90.0,-10.0/1"
    )
    assert str(recorder.requests[0].url) == expected
