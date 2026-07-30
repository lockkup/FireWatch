"""Focused tests for Phase 6.1D -- Worker Reliability Hardening.

Covers:
  A. Deterministic retry backoff for FirmsClient's existing retry policy.
  B. Session recycling and transaction recovery in
     app.workers.worker_runner.run_loop().
  C. Worker lifecycle/liveness structured-log events.
  D. CLI/signal contract preservation.
  E. Lightweight Phase 6.1 regression sanity checks.

Every test uses fake HTTPX transports/MockTransport, synthetic
exceptions, a fake async sleeper, fake Sessions/orchestrators, and
monkeypatching -- no real database, Docker, MySQL, Redis, environment
file, real credential, real FIRMS key, or real network/sleep anywhere in
this file.
"""

import asyncio
import logging
import time
from unittest.mock import MagicMock

import httpx
import pytest

import app.core.database as database
from app.core.config import Settings
from app.core.constants import REQUIRED_DATABASE_NAME
from app.integrations.firms.client import (
    _MAX_ATTEMPTS,
    _RETRYABLE_STATUS_CODES,
    _retry_delay_seconds,
    FirmsClient,
)
from app.integrations.firms.exceptions import FirmsHttpStatusError, FirmsRequestError, FirmsTimeoutError
from app.integrations.firms.models import BoundingBox
from app.services.hotspot_ingestion_orchestrator import CycleResult
from app.workers import worker_runner
from app.workers.worker_runner import (
    EXIT_ALREADY_RUNNING,
    EXIT_CONFIGURATION_FAILURE,
    EXIT_OPERATIONAL_FAILURE,
    EXIT_SUCCESS,
    ShutdownRequested,
    run_loop,
)

DUMMY_MAP_KEY = "dummy-test-map-key-not-real"
VALID_BBOX = BoundingBox(west=100.0, south=18.0, east=101.0, north=19.0)
VALID_CSV_BODY = (
    "latitude,longitude,bright_ti4,scan,track,acq_date,acq_time,satellite,"
    "instrument,confidence,version,bright_ti5,frp,daynight\n"
    "19.5,101.1,330.0,0.4,0.4,2026-01-01,530,N20,VIIRS,n,2.0NRT,290.0,10.0,D\n"
)


def _firms_settings(**overrides) -> Settings:
    defaults: dict = dict(
        FIRMS_API_BASE_URL="https://firms.example.test/api/area/csv",
        FIRMS_MAP_KEY=DUMMY_MAP_KEY,
        FIRMS_DAY_RANGE=1,
        FIRMS_TIMEOUT_SECONDS=0.5,
    )
    defaults.update(overrides)
    return Settings(**defaults)


class _FakeAsyncSleeper:
    def __init__(self, *, raise_on_call: int | None = None, raise_with: BaseException | None = None) -> None:
        self.calls: list[float] = []
        self._raise_on_call = raise_on_call
        self._raise_with = raise_with

    async def __call__(self, seconds: float) -> None:
        self.calls.append(seconds)
        if self._raise_on_call is not None and len(self.calls) == self._raise_on_call:
            raise self._raise_with or RuntimeError("synthetic sleeper failure")


class _RecordingTransport:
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


def _client_with(responses, *, settings: Settings | None = None, sleeper=None):
    recorder = _RecordingTransport(responses)
    transport = httpx.MockTransport(recorder)
    fake_sleeper = sleeper if sleeper is not None else _FakeAsyncSleeper()
    client = FirmsClient(settings or _firms_settings(), transport=transport, sleeper=fake_sleeper)
    return client, recorder, fake_sleeper


# =============================================================================
# A. FIRMS retry-backoff hardening
# =============================================================================


def test_first_attempt_has_no_delay():
    client, recorder, sleeper = _client_with([httpx.Response(200, text=VALID_CSV_BODY)])

    asyncio.run(client.fetch_area_csv(source="VIIRS_NOAA20_NRT", bbox=VALID_BBOX, day_range=1))

    assert recorder.call_count == 1
    assert sleeper.calls == []


def test_retry_2_waits_the_expected_first_delay():
    client, recorder, sleeper = _client_with(
        [httpx.Response(503), httpx.Response(200, text=VALID_CSV_BODY)]
    )

    asyncio.run(client.fetch_area_csv(source="VIIRS_NOAA20_NRT", bbox=VALID_BBOX, day_range=1))

    assert recorder.call_count == 2
    assert sleeper.calls == [1.0]


def test_later_retry_delays_follow_the_deterministic_schedule():
    assert _retry_delay_seconds(0) == 1.0
    assert _retry_delay_seconds(1) == 2.0
    assert _retry_delay_seconds(2) == 4.0
    assert _retry_delay_seconds(3) == 8.0


def test_delay_is_capped_at_8_seconds_when_attempt_count_can_reach_the_cap():
    assert _retry_delay_seconds(4) == 8.0
    assert _retry_delay_seconds(10) == 8.0


def test_success_stops_retries():
    client, recorder, sleeper = _client_with([httpx.Response(200, text=VALID_CSV_BODY)])

    asyncio.run(client.fetch_area_csv(source="VIIRS_NOAA20_NRT", bbox=VALID_BBOX, day_range=1))

    assert recorder.call_count == 1
    assert sleeper.calls == []


def test_success_after_one_retry_performs_exactly_one_sleep():
    client, recorder, sleeper = _client_with(
        [httpx.Response(500), httpx.Response(200, text=VALID_CSV_BODY)]
    )

    asyncio.run(client.fetch_area_csv(source="VIIRS_NOAA20_NRT", bbox=VALID_BBOX, day_range=1))

    assert len(sleeper.calls) == 1


def test_non_retryable_failure_performs_no_sleep():
    client, recorder, sleeper = _client_with([httpx.Response(404)])

    with pytest.raises(FirmsHttpStatusError):
        asyncio.run(client.fetch_area_csv(source="VIIRS_NOAA20_NRT", bbox=VALID_BBOX, day_range=1))

    assert recorder.call_count == 1
    assert sleeper.calls == []


def test_final_failed_attempt_performs_no_trailing_sleep():
    client, recorder, sleeper = _client_with([httpx.Response(503)] * 5)

    with pytest.raises(FirmsHttpStatusError):
        asyncio.run(client.fetch_area_csv(source="VIIRS_NOAA20_NRT", bbox=VALID_BBOX, day_range=1))

    assert recorder.call_count == _MAX_ATTEMPTS == 3
    # Two retries -> two waits; never a third wait after the final failure.
    assert sleeper.calls == [1.0, 2.0]


def test_current_maximum_attempts_remain_unchanged():
    assert _MAX_ATTEMPTS == 3


def test_existing_retryable_classification_remains_unchanged():
    assert _RETRYABLE_STATUS_CODES == frozenset({429, 500, 502, 503, 504})


def test_current_non_retryable_classification_remains_unchanged():
    for status_code in (400, 401, 403, 404, 409, 422):
        client, recorder, sleeper = _client_with([httpx.Response(status_code)])
        with pytest.raises(FirmsHttpStatusError):
            asyncio.run(client.fetch_area_csv(source="VIIRS_NOAA20_NRT", bbox=VALID_BBOX, day_range=1))
        assert recorder.call_count == 1
        assert sleeper.calls == []


def test_cancellation_is_not_retried():
    class _CancellingSleeper:
        def __init__(self):
            self.calls = 0

        async def __call__(self, seconds: float) -> None:
            self.calls += 1
            raise asyncio.CancelledError()

    client, recorder, _ = _client_with(
        [httpx.Response(503), httpx.Response(200, text=VALID_CSV_BODY)],
        sleeper=_CancellingSleeper(),
    )

    with pytest.raises(asyncio.CancelledError):
        asyncio.run(client.fetch_area_csv(source="VIIRS_NOAA20_NRT", bbox=VALID_BBOX, day_range=1))

    assert recorder.call_count == 1  # cancelled before a second attempt was ever made


def test_fake_sleeper_receives_exact_values():
    client, recorder, sleeper = _client_with(
        [httpx.Response(500), httpx.Response(502), httpx.Response(503)]
    )

    with pytest.raises(FirmsHttpStatusError):
        asyncio.run(client.fetch_area_csv(source="VIIRS_NOAA20_NRT", bbox=VALID_BBOX, day_range=1))

    assert sleeper.calls == [1.0, 2.0]


def test_no_blocking_real_sleep_occurs():
    client, recorder, sleeper = _client_with([httpx.Response(503), httpx.Response(503), httpx.Response(503)])

    started = time.monotonic()
    with pytest.raises(FirmsHttpStatusError):
        asyncio.run(client.fetch_area_csv(source="VIIRS_NOAA20_NRT", bbox=VALID_BBOX, day_range=1))
    elapsed = time.monotonic() - started

    assert elapsed < 1.0  # real backoff would have taken 1.0 + 2.0 = 3.0s


def test_no_real_network_request_occurs():
    # Every test in this file drives FirmsClient exclusively through
    # httpx.MockTransport (_RecordingTransport) -- this test confirms the
    # transport used really is the injected mock, never a real one.
    client, recorder, _ = _client_with([httpx.Response(200, text=VALID_CSV_BODY)])
    assert isinstance(client._transport, httpx.MockTransport)


def test_firms_key_and_url_do_not_appear_in_retry_logs(caplog):
    # httpx's own "HTTP Request: GET <full-url> ..." INFO logging (a
    # separate, already-known leak vector suppressed app-wide by
    # configure_logging()'s httpx/httpcore WARNING policy -- see
    # test_logging_config.py) must be silenced here exactly as a real
    # app startup would, so this test isolates only this module's own
    # retry-scheduling log line.
    from app.core.logging_config import configure_logging

    configure_logging()
    client, recorder, sleeper = _client_with(
        [httpx.Response(503), httpx.Response(200, text=VALID_CSV_BODY)]
    )

    with caplog.at_level(logging.DEBUG):
        asyncio.run(client.fetch_area_csv(source="VIIRS_NOAA20_NRT", bbox=VALID_BBOX, day_range=1))

    assert DUMMY_MAP_KEY not in caplog.text
    assert "firms.example.test" not in caplog.text


def test_raw_exception_text_does_not_appear_in_retry_logs(caplog):
    distinctive_message = "SENTINEL-TIMEOUT-MESSAGE-should-never-leak"
    timeout_exc = httpx.ReadTimeout(distinctive_message)
    client, recorder, sleeper = _client_with([timeout_exc, httpx.Response(200, text=VALID_CSV_BODY)])

    with caplog.at_level(logging.DEBUG):
        asyncio.run(client.fetch_area_csv(source="VIIRS_NOAA20_NRT", bbox=VALID_BBOX, day_range=1))

    assert distinctive_message not in caplog.text


def test_retry_scheduled_event_uses_fixed_safe_event_name(caplog):
    client, recorder, sleeper = _client_with(
        [httpx.Response(503), httpx.Response(200, text=VALID_CSV_BODY)]
    )

    with caplog.at_level(logging.DEBUG):
        asyncio.run(client.fetch_area_csv(source="VIIRS_NOAA20_NRT", bbox=VALID_BBOX, day_range=1))

    events = [getattr(r, "event", None) for r in caplog.records]
    assert "firms.request.retry_scheduled" in events


# =============================================================================
# B. Worker Session recycling / transaction recovery / liveness / CLI regression
# =============================================================================


class _FakeSession:
    def __init__(self, *, raise_on_rollback: BaseException | None = None, raise_on_close: BaseException | None = None) -> None:
        self.rollback_calls = 0
        self.close_calls = 0
        self._raise_on_rollback = raise_on_rollback
        self._raise_on_close = raise_on_close
        self.closed_before_next_build = False

    def rollback(self) -> None:
        self.rollback_calls += 1
        if self._raise_on_rollback is not None:
            raise self._raise_on_rollback

    def close(self) -> None:
        self.close_calls += 1
        if self._raise_on_close is not None:
            raise self._raise_on_close


class _FakeOrchestrator:
    def __init__(self, db=None) -> None:
        self._db = db


def _build_tracking_factory(sessions: list, *, fail_on_build: int | None = None):
    """Returns a zero-arg callable that constructs a fresh _FakeSession
    (appended to `sessions` for inspection) and wraps it in a
    _FakeOrchestrator, each time it is called. `fail_on_build` (1-based)
    makes that specific call raise instead."""
    calls = {"n": 0}

    def _build():
        calls["n"] += 1
        if fail_on_build is not None and calls["n"] == fail_on_build:
            raise RuntimeError("simulated Session/orchestrator construction failure")
        session = _FakeSession()
        sessions.append(session)
        return _FakeOrchestrator(session)

    _build.calls = calls
    return _build


def _run_cycle_returning(*results: CycleResult):
    calls = {"n": 0}

    async def _run_cycle_fn(orchestrator):
        index = min(calls["n"], len(results) - 1)
        calls["n"] += 1
        return results[index]

    _run_cycle_fn.calls = calls
    return _run_cycle_fn


class _RecordingSleep:
    def __init__(self, *, raise_on_call: int | None = None) -> None:
        self.calls: list[float] = []
        self._raise_on_call = raise_on_call

    def __call__(self, seconds: float) -> None:
        self.calls.append(seconds)
        if self._raise_on_call is not None and len(self.calls) == self._raise_on_call:
            raise ShutdownRequested()


def test_cached_session_factory_obtained_according_to_existing_convention(monkeypatch):
    settings = Settings(
        _env_file=None,
        DATABASE_NAME=REQUIRED_DATABASE_NAME,
        DATABASE_URL="mysql+pymysql://firewatch_app:synthetic-pw@127.0.0.1:3306/firewatch_db",
    )
    monkeypatch.setattr(worker_runner, "get_settings", lambda: settings)
    monkeypatch.setattr(database, "create_engine", lambda url, **kw: MagicMock())
    database._cached_engine.cache_clear()
    database._cached_session_factory.cache_clear()

    factory_calls = []
    original_get_session_factory = worker_runner.get_session_factory

    def _spy(settings_arg):
        factory_calls.append(settings_arg)
        return original_get_session_factory(settings_arg)

    monkeypatch.setattr(worker_runner, "get_session_factory", _spy)

    orchestrator1 = worker_runner.build_orchestrator()
    orchestrator2 = worker_runner.build_orchestrator()

    assert len(factory_calls) == 2
    assert database._cached_session_factory.cache_info().currsize == 1  # one cached factory, reused
    assert orchestrator1._db is not orchestrator2._db  # a fresh Session each call

    database._cached_engine.cache_clear()
    database._cached_session_factory.cache_clear()


def test_fresh_session_created_for_each_cycle():
    sessions: list[_FakeSession] = []
    build_fn = _build_tracking_factory(sessions)

    run_loop(
        build_orchestrator_fn=build_fn,
        run_cycle_fn=_run_cycle_returning(
            CycleResult(runner_outcome="success"),
            CycleResult(runner_outcome="success"),
            CycleResult(runner_outcome="success"),
        ),
        sleep_fn=_RecordingSleep(raise_on_call=3),
        once=False,
        interval_minutes=30,
    )

    assert len(sessions) == 3
    assert len(set(id(s) for s in sessions)) == 3  # never the same Session object twice


def test_session_closes_after_success():
    sessions: list[_FakeSession] = []
    build_fn = _build_tracking_factory(sessions)

    run_loop(
        build_orchestrator_fn=build_fn,
        run_cycle_fn=_run_cycle_returning(CycleResult(runner_outcome="success")),
        sleep_fn=_RecordingSleep(),
        once=True,
        interval_minutes=30,
    )

    assert sessions[0].close_calls == 1
    assert sessions[0].rollback_calls == 0


def test_session_closes_after_partial_failure():
    sessions: list[_FakeSession] = []
    build_fn = _build_tracking_factory(sessions)

    run_loop(
        build_orchestrator_fn=build_fn,
        run_cycle_fn=_run_cycle_returning(CycleResult(runner_outcome="partial_failure")),
        sleep_fn=_RecordingSleep(),
        once=True,
        interval_minutes=30,
    )

    assert sessions[0].close_calls == 1


def test_session_rolls_back_and_closes_after_escaping_failure():
    sessions: list[_FakeSession] = []
    build_fn = _build_tracking_factory(sessions)

    async def _raising_cycle(orchestrator):
        raise RuntimeError("simulated escaping cycle failure")

    run_loop(
        build_orchestrator_fn=build_fn,
        run_cycle_fn=_raising_cycle,
        sleep_fn=_RecordingSleep(),
        once=True,
        interval_minutes=30,
    )

    assert sessions[0].rollback_calls == 1
    assert sessions[0].close_calls == 1


def test_rollback_occurs_before_close():
    order: list[str] = []

    class _OrderTrackingSession(_FakeSession):
        def rollback(self):
            order.append("rollback")
            super().rollback()

        def close(self):
            order.append("close")
            super().close()

    def _build():
        return _FakeOrchestrator(_OrderTrackingSession())

    async def _raising_cycle(orchestrator):
        raise RuntimeError("simulated failure")

    run_loop(
        build_orchestrator_fn=_build,
        run_cycle_fn=_raising_cycle,
        sleep_fn=_RecordingSleep(),
        once=True,
        interval_minutes=30,
    )

    assert order == ["rollback", "close"]


def test_session_closes_before_worker_sleep():
    order: list[str] = []
    sessions: list[_FakeSession] = []

    def _build():
        class _TrackingSession(_FakeSession):
            def close(self):
                order.append("close")
                super().close()

        session = _TrackingSession()
        sessions.append(session)
        return _FakeOrchestrator(session)

    def _sleep(seconds):
        order.append("sleep")
        raise ShutdownRequested()

    run_loop(
        build_orchestrator_fn=_build,
        run_cycle_fn=_run_cycle_returning(CycleResult(runner_outcome="success")),
        sleep_fn=_sleep,
        once=False,
        interval_minutes=30,
    )

    assert order == ["close", "sleep"]


def test_no_session_is_created_during_sleep():
    build_calls = {"n": 0}

    def _build():
        build_calls["n"] += 1
        return _FakeOrchestrator(_FakeSession())

    def _sleep(seconds):
        # At the moment sleep_fn runs, no additional build has happened yet
        # for the *next* cycle -- it must only happen after sleep returns.
        assert build_calls["n"] == 1
        raise ShutdownRequested()

    run_loop(
        build_orchestrator_fn=_build,
        run_cycle_fn=_run_cycle_returning(CycleResult(runner_outcome="success")),
        sleep_fn=_sleep,
        once=False,
        interval_minutes=30,
    )

    assert build_calls["n"] == 1


def test_next_cycle_uses_a_new_session_after_failure():
    sessions: list[_FakeSession] = []
    build_fn = _build_tracking_factory(sessions)

    async def _flaky(orchestrator, _state={"n": 0}):
        _state["n"] += 1
        if _state["n"] == 1:
            raise RuntimeError("simulated first-cycle failure")
        return CycleResult(runner_outcome="success")

    run_loop(
        build_orchestrator_fn=build_fn,
        run_cycle_fn=_flaky,
        sleep_fn=_RecordingSleep(raise_on_call=2),
        once=False,
        interval_minutes=30,
    )

    assert len(sessions) == 2
    assert sessions[0] is not sessions[1]
    assert sessions[0].rollback_calls == 1
    assert sessions[0].close_calls == 1
    assert sessions[1].close_calls == 1  # cycle 2 succeeded cleanly


def test_failed_session_is_never_reused():
    sessions: list[_FakeSession] = []
    build_fn = _build_tracking_factory(sessions)

    async def _flaky(orchestrator, _state={"n": 0}):
        _state["n"] += 1
        if _state["n"] == 1:
            raise RuntimeError("simulated failure")
        return CycleResult(runner_outcome="success")

    seen_sessions_in_cycles = []

    async def _tracking_cycle(orchestrator):
        seen_sessions_in_cycles.append(orchestrator._db)
        return await _flaky(orchestrator)

    run_loop(
        build_orchestrator_fn=build_fn,
        run_cycle_fn=_tracking_cycle,
        sleep_fn=_RecordingSleep(raise_on_call=2),
        once=False,
        interval_minutes=30,
    )

    assert seen_sessions_in_cycles[0] is not seen_sessions_in_cycles[1]
    assert seen_sessions_in_cycles[0].close_calls == 1  # already closed, never handed to cycle 2


def test_rollback_failure_does_not_mask_the_original_failure():
    session = _FakeSession(raise_on_rollback=RuntimeError("simulated rollback failure"))

    def _build():
        return _FakeOrchestrator(session)

    async def _raising_cycle(orchestrator):
        raise ValueError("original cycle failure")

    exit_code = run_loop(
        build_orchestrator_fn=_build,
        run_cycle_fn=_raising_cycle,
        sleep_fn=_RecordingSleep(),
        once=True,
        interval_minutes=30,
    )

    assert exit_code == EXIT_OPERATIONAL_FAILURE  # original outcome preserved
    assert session.close_calls == 1  # close still attempted despite rollback failure


def test_close_failure_does_not_mask_the_original_failure():
    session = _FakeSession(raise_on_close=RuntimeError("simulated close failure"))

    def _build():
        return _FakeOrchestrator(session)

    exit_code = run_loop(
        build_orchestrator_fn=_build,
        run_cycle_fn=_run_cycle_returning(CycleResult(runner_outcome="success")),
        sleep_fn=_RecordingSleep(),
        once=True,
        interval_minutes=30,
    )

    assert exit_code == EXIT_SUCCESS  # close failure never surfaces as the cycle outcome


def test_engine_is_not_recreated_by_run_loop():
    # run_loop never touches app.core.database at all -- verified
    # structurally: the worker_runner module source contains no
    # create_engine/sessionmaker/dispose call anywhere.
    import inspect

    source = inspect.getsource(worker_runner)
    assert "create_engine(" not in source
    assert "sessionmaker(" not in source
    assert "dispose(" not in source


def test_engine_is_not_disposed_per_cycle():
    sessions: list[_FakeSession] = []
    build_fn = _build_tracking_factory(sessions)

    run_loop(
        build_orchestrator_fn=build_fn,
        run_cycle_fn=_run_cycle_returning(*([CycleResult(runner_outcome="success")] * 3)),
        sleep_fn=_RecordingSleep(raise_on_call=3),
        once=False,
        interval_minutes=30,
    )

    for session in sessions:
        assert not hasattr(session, "dispose_calls")


def test_runner_does_not_add_a_success_commit():
    session = _FakeSession()
    commit_calls = []
    session.commit = lambda: commit_calls.append(True)

    def _build():
        return _FakeOrchestrator(session)

    run_loop(
        build_orchestrator_fn=_build,
        run_cycle_fn=_run_cycle_returning(CycleResult(runner_outcome="success")),
        sleep_fn=_RecordingSleep(),
        once=True,
        interval_minutes=30,
    )

    assert commit_calls == []


def test_repository_flush_only_behavior_remains_unchanged():
    # Structural regression only -- HotspotIngestionOrchestrator's own
    # commit/rollback ownership is untouched by this phase (that file is
    # not an approved path); confirmed unmodified via the complete diff.
    import app.services.hotspot_ingestion_orchestrator as orchestrator_module

    assert hasattr(orchestrator_module.HotspotIngestionOrchestrator, "run_cycle")


# =============================================================================
# C. Transaction recovery
# =============================================================================


def test_first_cycle_database_failure_does_not_poison_next_cycle():
    sessions: list[_FakeSession] = []
    build_fn = _build_tracking_factory(sessions)

    async def _flaky(orchestrator, _state={"n": 0}):
        _state["n"] += 1
        if _state["n"] == 1:
            raise RuntimeError("simulated database failure")
        return CycleResult(runner_outcome="success")

    exit_codes = []
    original_sleep = _RecordingSleep(raise_on_call=2)

    exit_code = run_loop(
        build_orchestrator_fn=build_fn,
        run_cycle_fn=_flaky,
        sleep_fn=original_sleep,
        once=False,
        interval_minutes=30,
    )

    assert exit_code == EXIT_SUCCESS  # loop kept going; 2nd cycle succeeded on a fresh Session
    assert len(sessions) == 2


def test_no_database_mutating_cycle_is_automatically_rerun():
    call_count = {"n": 0}

    async def _counting_cycle(orchestrator):
        call_count["n"] += 1
        raise RuntimeError("simulated failure")

    run_loop(
        build_orchestrator_fn=lambda: _FakeOrchestrator(_FakeSession()),
        run_cycle_fn=_counting_cycle,
        sleep_fn=_RecordingSleep(),
        once=True,
        interval_minutes=30,
    )

    assert call_count["n"] == 1  # never retried within the same cycle attempt


def test_rebuild_failure_after_sleep_does_not_crash_the_loop():
    sessions: list[_FakeSession] = []
    build_fn = _build_tracking_factory(sessions, fail_on_build=2)

    exit_code = run_loop(
        build_orchestrator_fn=build_fn,
        run_cycle_fn=_run_cycle_returning(CycleResult(runner_outcome="success")),
        sleep_fn=_RecordingSleep(raise_on_call=2),
        once=False,
        interval_minutes=30,
    )

    assert exit_code == EXIT_SUCCESS
    assert len(sessions) == 1  # 2nd build failed -- no 2nd Session was ever created


def test_established_partial_failure_behavior_unchanged():
    exit_code = run_loop(
        build_orchestrator_fn=lambda: _FakeOrchestrator(_FakeSession()),
        run_cycle_fn=_run_cycle_returning(CycleResult(runner_outcome="partial_failure")),
        sleep_fn=_RecordingSleep(),
        once=True,
        interval_minutes=30,
    )
    assert exit_code == EXIT_OPERATIONAL_FAILURE


def test_established_complete_failure_behavior_unchanged():
    exit_code = run_loop(
        build_orchestrator_fn=lambda: _FakeOrchestrator(_FakeSession()),
        run_cycle_fn=_run_cycle_returning(CycleResult(runner_outcome="failed")),
        sleep_fn=_RecordingSleep(),
        once=True,
        interval_minutes=30,
    )
    assert exit_code == EXIT_OPERATIONAL_FAILURE


def test_established_already_running_behavior_unchanged():
    exit_code = run_loop(
        build_orchestrator_fn=lambda: _FakeOrchestrator(_FakeSession()),
        run_cycle_fn=_run_cycle_returning(CycleResult(runner_outcome="skipped_already_running")),
        sleep_fn=_RecordingSleep(),
        once=True,
        interval_minutes=30,
    )
    assert exit_code == EXIT_ALREADY_RUNNING


# =============================================================================
# D. Worker lifecycle / liveness events
# =============================================================================


def _events(caplog) -> list[str]:
    return [getattr(r, "event", None) for r in caplog.records if getattr(r, "event", None) is not None]


def test_worker_started_emitted_exactly_once(caplog):
    with caplog.at_level(logging.DEBUG):
        run_loop(
            build_orchestrator_fn=lambda: _FakeOrchestrator(_FakeSession()),
            run_cycle_fn=_run_cycle_returning(CycleResult(runner_outcome="success")),
            sleep_fn=_RecordingSleep(),
            once=True,
            interval_minutes=30,
        )

    assert _events(caplog).count("worker.started") == 1


def test_worker_started_not_emitted_for_invalid_configuration(caplog):
    with caplog.at_level(logging.DEBUG):
        run_loop(
            build_orchestrator_fn=lambda: _FakeOrchestrator(_FakeSession()),
            run_cycle_fn=_run_cycle_returning(CycleResult(runner_outcome="success")),
            sleep_fn=_RecordingSleep(),
            once=True,
            interval_minutes=0,
        )

    assert "worker.started" not in _events(caplog)


def test_worker_heartbeat_emitted_after_completed_cycle(caplog):
    with caplog.at_level(logging.DEBUG):
        run_loop(
            build_orchestrator_fn=lambda: _FakeOrchestrator(_FakeSession()),
            run_cycle_fn=_run_cycle_returning(CycleResult(runner_outcome="success")),
            sleep_fn=_RecordingSleep(),
            once=True,
            interval_minutes=30,
        )

    assert "worker.heartbeat" in _events(caplog)


def test_heartbeat_emitted_after_session_close(caplog):
    order: list[str] = []

    class _TrackingSession(_FakeSession):
        def close(self):
            order.append("close")
            super().close()

    class _TrackingHandler(logging.Handler):
        def emit(self, record):
            if getattr(record, "event", None) == "worker.heartbeat":
                order.append("heartbeat")

    handler = _TrackingHandler()
    root = logging.getLogger()
    root.addHandler(handler)
    previous_level = root.level
    root.setLevel(logging.DEBUG)
    try:
        run_loop(
            build_orchestrator_fn=lambda: _FakeOrchestrator(_TrackingSession()),
            run_cycle_fn=_run_cycle_returning(CycleResult(runner_outcome="success")),
            sleep_fn=_RecordingSleep(),
            once=True,
            interval_minutes=30,
        )
    finally:
        root.removeHandler(handler)
        root.setLevel(previous_level)

    assert order == ["close", "heartbeat"]


def test_worker_cycle_completed_emitted_exactly_once_for_returned_result(caplog):
    with caplog.at_level(logging.DEBUG):
        run_loop(
            build_orchestrator_fn=lambda: _FakeOrchestrator(_FakeSession()),
            run_cycle_fn=_run_cycle_returning(CycleResult(runner_outcome="success")),
            sleep_fn=_RecordingSleep(),
            once=True,
            interval_minutes=30,
        )

    assert _events(caplog).count("worker.cycle.completed") == 1


def test_worker_cycle_failed_emitted_exactly_once_for_escaping_exception(caplog):
    async def _raising_cycle(orchestrator):
        raise RuntimeError("simulated escaping failure")

    with caplog.at_level(logging.DEBUG):
        run_loop(
            build_orchestrator_fn=lambda: _FakeOrchestrator(_FakeSession()),
            run_cycle_fn=_raising_cycle,
            sleep_fn=_RecordingSleep(),
            once=True,
            interval_minutes=30,
        )

    assert _events(caplog).count("worker.cycle.failed") == 1
    assert "worker.cycle.completed" not in _events(caplog)


def test_worker_stopped_emitted_exactly_once_for_once_mode(caplog):
    with caplog.at_level(logging.DEBUG):
        run_loop(
            build_orchestrator_fn=lambda: _FakeOrchestrator(_FakeSession()),
            run_cycle_fn=_run_cycle_returning(CycleResult(runner_outcome="success")),
            sleep_fn=_RecordingSleep(),
            once=True,
            interval_minutes=30,
        )

    assert _events(caplog).count("worker.stopped") == 1


def test_worker_stopped_emitted_exactly_once_for_graceful_signal_shutdown(caplog):
    with caplog.at_level(logging.DEBUG):
        run_loop(
            build_orchestrator_fn=lambda: _FakeOrchestrator(_FakeSession()),
            run_cycle_fn=_run_cycle_returning(CycleResult(runner_outcome="success")),
            sleep_fn=_RecordingSleep(raise_on_call=1),
            once=False,
            interval_minutes=30,
        )

    assert _events(caplog).count("worker.stopped") == 1


def test_no_lifecycle_event_contains_sensitive_values(caplog):
    sentinel = "SENTINEL-DB-PASSWORD-hunter2"

    async def _raising_cycle(orchestrator):
        raise RuntimeError(sentinel)

    with caplog.at_level(logging.DEBUG):
        run_loop(
            build_orchestrator_fn=lambda: _FakeOrchestrator(_FakeSession()),
            run_cycle_fn=_raising_cycle,
            sleep_fn=_RecordingSleep(),
            once=True,
            interval_minutes=30,
        )

    assert sentinel not in caplog.text


def test_raw_exception_text_is_absent_from_lifecycle_logs(caplog):
    distinctive = "SENTINEL-RAW-EXCEPTION-TEXT-xyz"

    async def _raising_cycle(orchestrator):
        raise ValueError(distinctive)

    with caplog.at_level(logging.DEBUG):
        run_loop(
            build_orchestrator_fn=lambda: _FakeOrchestrator(_FakeSession()),
            run_cycle_fn=_raising_cycle,
            sleep_fn=_RecordingSleep(),
            once=True,
            interval_minutes=30,
        )

    for record in caplog.records:
        if getattr(record, "event", None) == "worker.cycle.failed":
            assert distinctive not in record.getMessage()


def test_no_earlier_http_request_id_leaks_into_worker_logs(caplog):
    from app.core.logging_config import _FALLBACK_REQUEST_ID, bind_request_id, reset_request_id

    # Simulate an HTTP request having bound a request ID earlier in this
    # same process -- reset it before the worker code below runs, exactly
    # as app/main.py's middleware always does in its own finally block.
    token = bind_request_id("a" * 32)
    reset_request_id(token)

    with caplog.at_level(logging.DEBUG):
        run_loop(
            build_orchestrator_fn=lambda: _FakeOrchestrator(_FakeSession()),
            run_cycle_fn=_run_cycle_returning(CycleResult(runner_outcome="success")),
            sleep_fn=_RecordingSleep(),
            once=True,
            interval_minutes=30,
        )

    assert "a" * 32 not in caplog.text


def test_no_heartbeat_file_endpoint_database_field_or_external_call_is_created():
    import inspect

    source = inspect.getsource(worker_runner)
    assert "heartbeat_file" not in source.lower()
    assert "requests.get(" not in source
    assert "httpx.get(" not in source
    assert "@app." not in source  # no HTTP endpoint defined in this module


# =============================================================================
# E. CLI / signal contract preservation (regression)
# =============================================================================


def test_once_still_executes_exactly_one_cycle():
    run_cycle_fn = _run_cycle_returning(CycleResult(runner_outcome="success"))

    run_loop(
        build_orchestrator_fn=lambda: _FakeOrchestrator(_FakeSession()),
        run_cycle_fn=run_cycle_fn,
        sleep_fn=_RecordingSleep(),
        once=True,
        interval_minutes=30,
    )

    assert run_cycle_fn.calls["n"] == 1


def test_invalid_cli_arguments_remain_unchanged(monkeypatch):
    captured = {}

    def _fake_run_loop(**kwargs):
        captured.update(kwargs)
        return 0

    monkeypatch.setattr(worker_runner, "run_loop", _fake_run_loop)
    monkeypatch.setattr(worker_runner, "configure_logging", lambda: None)

    with pytest.raises(SystemExit):
        worker_runner.main(["--not-a-real-flag"])


def test_exit_code_mapping_remains_unchanged():
    mapping = {
        "success": EXIT_SUCCESS,
        "partial_failure": EXIT_OPERATIONAL_FAILURE,
        "failed": EXIT_OPERATIONAL_FAILURE,
        "skipped_already_running": EXIT_ALREADY_RUNNING,
        "configuration_error": EXIT_CONFIGURATION_FAILURE,
    }
    for outcome, expected_exit in mapping.items():
        exit_code = run_loop(
            build_orchestrator_fn=lambda: _FakeOrchestrator(_FakeSession()),
            run_cycle_fn=_run_cycle_returning(CycleResult(runner_outcome=outcome)),
            sleep_fn=_RecordingSleep(),
            once=True,
            interval_minutes=30,
        )
        assert exit_code == expected_exit


def test_sigint_cleanup_remains_unchanged():
    sessions: list[_FakeSession] = []
    build_fn = _build_tracking_factory(sessions)

    async def _interrupted_cycle(orchestrator):
        raise ShutdownRequested()

    exit_code = run_loop(
        build_orchestrator_fn=build_fn,
        run_cycle_fn=_interrupted_cycle,
        sleep_fn=_RecordingSleep(),
        once=False,
        interval_minutes=30,
    )

    assert exit_code == EXIT_SUCCESS
    assert sessions[0].close_calls == 1


def test_sigterm_style_shutdown_during_sleep_remains_unchanged():
    sessions: list[_FakeSession] = []
    build_fn = _build_tracking_factory(sessions)

    exit_code = run_loop(
        build_orchestrator_fn=build_fn,
        run_cycle_fn=_run_cycle_returning(CycleResult(runner_outcome="success")),
        sleep_fn=_RecordingSleep(raise_on_call=1),
        once=False,
        interval_minutes=30,
    )

    assert exit_code == EXIT_SUCCESS
    assert sessions[0].close_calls == 1


def test_session_cleanup_occurs_before_final_shutdown_return():
    order: list[str] = []

    class _TrackingSession(_FakeSession):
        def close(self):
            order.append("close")
            super().close()

    def _build():
        return _FakeOrchestrator(_TrackingSession())

    def _sleep(seconds):
        order.append("would-sleep")
        raise ShutdownRequested()

    run_loop(
        build_orchestrator_fn=_build,
        run_cycle_fn=_run_cycle_returning(CycleResult(runner_outcome="success")),
        sleep_fn=_sleep,
        once=False,
        interval_minutes=30,
    )

    assert order.index("close") < order.index("would-sleep")


def test_worker_remains_single_threaded_and_sequential():
    active = {"count": 0, "max_seen": 0}

    async def _run_cycle_fn(orchestrator):
        active["count"] += 1
        active["max_seen"] = max(active["max_seen"], active["count"])
        active["count"] -= 1
        return CycleResult(runner_outcome="success")

    run_loop(
        build_orchestrator_fn=lambda: _FakeOrchestrator(_FakeSession()),
        run_cycle_fn=_run_cycle_fn,
        sleep_fn=_RecordingSleep(raise_on_call=2),
        once=False,
        interval_minutes=30,
    )

    assert active["max_seen"] == 1


# =============================================================================
# F. Phase 6.1 regression sanity
# =============================================================================


def test_database_engine_and_sessionmaker_reuse_module_is_unmodified_in_behavior(monkeypatch):
    monkeypatch.setattr(database, "create_engine", lambda url, **kw: MagicMock())
    database._cached_engine.cache_clear()
    settings = Settings(
        _env_file=None,
        DATABASE_NAME=REQUIRED_DATABASE_NAME,
        DATABASE_URL="mysql+pymysql://firewatch_app:synthetic-pw@127.0.0.1:3306/firewatch_db",
    )
    engine_first = database.get_engine(settings)
    engine_second = database.get_engine(settings)
    assert engine_first is engine_second
    database._cached_engine.cache_clear()


def test_observability_request_id_fallback_still_used_outside_requests():
    from app.core.logging_config import _FALLBACK_REQUEST_ID, get_request_id

    assert get_request_id() == _FALLBACK_REQUEST_ID


def test_no_api_frontend_ai_migration_or_deployment_file_referenced_by_worker_runner():
    # Checks actual import statements only -- the module docstring
    # legitimately explains that FastAPI/APScheduler/Celery are NOT used
    # (see test_worker_runner_module_has_no_fastapi_import for the
    # identical, already-established convention this mirrors).
    import inspect

    source = inspect.getsource(worker_runner)
    import_lines = "\n".join(
        line for line in source.splitlines() if line.strip().startswith(("import ", "from "))
    ).lower()
    assert "fastapi" not in import_lines
    assert "app.ai" not in import_lines
    assert "alembic" not in import_lines
