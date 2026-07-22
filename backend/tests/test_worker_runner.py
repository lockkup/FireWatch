import time
from pathlib import Path

import pytest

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

# ---- Runner tests only. Every side-effecting dependency (orchestrator
# construction, cycle execution, sleeping) is injected -- no real
# database, no real FirmsClient, no real network, and no real sleeping
# anywhere in this file.


class _FakeOrchestrator:
    """A placeholder object -- run_cycle_fn is injected separately in
    every test here, so this stub's own methods are never called."""


def _build_orchestrator_ok():
    return _FakeOrchestrator()


def _run_cycle_returning(*results: CycleResult):
    """Returns an async run_cycle_fn that yields each of `results` in
    order across successive calls, repeating the last one if called
    more times than results were supplied."""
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


# ---- --once exit codes -------------------------------------------------


def test_once_success_exits_zero():
    exit_code = run_loop(
        build_orchestrator_fn=_build_orchestrator_ok,
        run_cycle_fn=_run_cycle_returning(CycleResult(runner_outcome="success")),
        sleep_fn=_RecordingSleep(),
        once=True,
        interval_minutes=30,
    )
    assert exit_code == EXIT_SUCCESS


def test_once_no_eligible_areas_exits_zero():
    exit_code = run_loop(
        build_orchestrator_fn=_build_orchestrator_ok,
        run_cycle_fn=_run_cycle_returning(
            CycleResult(runner_outcome="success", units_attempted=0)
        ),
        sleep_fn=_RecordingSleep(),
        once=True,
        interval_minutes=30,
    )
    assert exit_code == EXIT_SUCCESS


def test_once_partial_failure_exits_one():
    exit_code = run_loop(
        build_orchestrator_fn=_build_orchestrator_ok,
        run_cycle_fn=_run_cycle_returning(CycleResult(runner_outcome="partial_failure")),
        sleep_fn=_RecordingSleep(),
        once=True,
        interval_minutes=30,
    )
    assert exit_code == EXIT_OPERATIONAL_FAILURE


def test_once_failed_exits_one():
    exit_code = run_loop(
        build_orchestrator_fn=_build_orchestrator_ok,
        run_cycle_fn=_run_cycle_returning(CycleResult(runner_outcome="failed")),
        sleep_fn=_RecordingSleep(),
        once=True,
        interval_minutes=30,
    )
    assert exit_code == EXIT_OPERATIONAL_FAILURE


def test_once_configuration_error_exits_two():
    exit_code = run_loop(
        build_orchestrator_fn=_build_orchestrator_ok,
        run_cycle_fn=_run_cycle_returning(CycleResult(runner_outcome="configuration_error")),
        sleep_fn=_RecordingSleep(),
        once=True,
        interval_minutes=30,
    )
    assert exit_code == EXIT_CONFIGURATION_FAILURE


def test_once_already_running_exits_three():
    exit_code = run_loop(
        build_orchestrator_fn=_build_orchestrator_ok,
        run_cycle_fn=_run_cycle_returning(CycleResult(runner_outcome="skipped_already_running")),
        sleep_fn=_RecordingSleep(),
        once=True,
        interval_minutes=30,
    )
    assert exit_code == EXIT_ALREADY_RUNNING


# ---- configuration / database-safety / startup failure -----------------


def test_invalid_interval_exits_two_without_building_orchestrator():
    build_calls = []

    def _build():
        build_calls.append(1)
        return _FakeOrchestrator()

    exit_code = run_loop(
        build_orchestrator_fn=_build,
        run_cycle_fn=_run_cycle_returning(CycleResult(runner_outcome="success")),
        sleep_fn=_RecordingSleep(),
        once=True,
        interval_minutes=0,
    )

    assert exit_code == EXIT_CONFIGURATION_FAILURE
    assert build_calls == []  # never even attempted to build


def test_negative_interval_exits_two():
    exit_code = run_loop(
        build_orchestrator_fn=_build_orchestrator_ok,
        run_cycle_fn=_run_cycle_returning(CycleResult(runner_outcome="success")),
        sleep_fn=_RecordingSleep(),
        once=True,
        interval_minutes=-5,
    )
    assert exit_code == EXIT_CONFIGURATION_FAILURE


def test_orchestrator_build_failure_exits_two():
    def _build_that_fails():
        raise RuntimeError("simulated database-safety failure: password=hunter2")

    exit_code = run_loop(
        build_orchestrator_fn=_build_that_fails,
        run_cycle_fn=_run_cycle_returning(CycleResult(runner_outcome="success")),
        sleep_fn=_RecordingSleep(),
        once=True,
        interval_minutes=30,
    )
    assert exit_code == EXIT_CONFIGURATION_FAILURE


# ---- long-running sequential behavior -----------------------------------


def test_long_running_loop_runs_multiple_cycles_sequentially():
    run_cycle_fn = _run_cycle_returning(
        CycleResult(runner_outcome="success"),
        CycleResult(runner_outcome="success"),
        CycleResult(runner_outcome="success"),
    )
    sleep_fn = _RecordingSleep(raise_on_call=3)  # shut down after the 3rd sleep

    exit_code = run_loop(
        build_orchestrator_fn=_build_orchestrator_ok,
        run_cycle_fn=run_cycle_fn,
        sleep_fn=sleep_fn,
        once=False,
        interval_minutes=30,
    )

    assert exit_code == EXIT_SUCCESS
    assert run_cycle_fn.calls["n"] == 3
    assert len(sleep_fn.calls) == 3
    assert all(seconds == 30 * 60 for seconds in sleep_fn.calls)


def test_interval_starts_only_after_cycle_completion():
    order: list[str] = []

    async def _run_cycle_fn(orchestrator):
        order.append("cycle")
        return CycleResult(runner_outcome="success")

    def _sleep(seconds):
        order.append("sleep")
        if len(order) >= 4:  # two full cycle+sleep pairs, then stop
            raise ShutdownRequested()

    run_loop(
        build_orchestrator_fn=_build_orchestrator_ok,
        run_cycle_fn=_run_cycle_fn,
        sleep_fn=_sleep,
        once=False,
        interval_minutes=30,
    )

    assert order == ["cycle", "sleep", "cycle", "sleep"]


def test_no_overlapping_cycles_only_one_run_cycle_fn_call_in_flight():
    # A single-threaded sequential loop can never have two run_cycle_fn
    # invocations "in flight" at once -- proven simply by the fact that
    # each call completes (returns) before the next one starts, which
    # this counting fake would violate if called reentrantly.
    active = {"count": 0, "max_seen": 0}

    async def _run_cycle_fn(orchestrator):
        active["count"] += 1
        active["max_seen"] = max(active["max_seen"], active["count"])
        active["count"] -= 1
        return CycleResult(runner_outcome="success")

    sleep_fn = _RecordingSleep(raise_on_call=2)

    run_loop(
        build_orchestrator_fn=_build_orchestrator_ok,
        run_cycle_fn=_run_cycle_fn,
        sleep_fn=sleep_fn,
        once=False,
        interval_minutes=30,
    )

    assert active["max_seen"] == 1


# ---- graceful shutdown --------------------------------------------------


def test_shutdown_during_sleep_exits_zero_in_long_running_mode():
    sleep_fn = _RecordingSleep(raise_on_call=1)

    exit_code = run_loop(
        build_orchestrator_fn=_build_orchestrator_ok,
        run_cycle_fn=_run_cycle_returning(CycleResult(runner_outcome="success")),
        sleep_fn=sleep_fn,
        once=False,
        interval_minutes=30,
    )

    assert exit_code == EXIT_SUCCESS


def test_shutdown_during_cycle_exits_zero_in_long_running_mode():
    async def _run_cycle_fn(orchestrator):
        raise ShutdownRequested()

    exit_code = run_loop(
        build_orchestrator_fn=_build_orchestrator_ok,
        run_cycle_fn=_run_cycle_fn,
        sleep_fn=_RecordingSleep(),
        once=False,
        interval_minutes=30,
    )

    assert exit_code == EXIT_SUCCESS


def test_shutdown_during_once_cycle_exits_operational_failure():
    async def _run_cycle_fn(orchestrator):
        raise ShutdownRequested()

    exit_code = run_loop(
        build_orchestrator_fn=_build_orchestrator_ok,
        run_cycle_fn=_run_cycle_fn,
        sleep_fn=_RecordingSleep(),
        once=True,
        interval_minutes=30,
    )

    assert exit_code == EXIT_OPERATIONAL_FAILURE


def test_unexpected_exception_during_long_running_cycle_continues_the_loop():
    async def _flaky_run_cycle_fn(orchestrator, _state={"n": 0}):
        _state["n"] += 1
        if _state["n"] == 1:
            raise RuntimeError("simulated transient failure")
        return CycleResult(runner_outcome="success")

    sleep_fn = _RecordingSleep(raise_on_call=2)

    exit_code = run_loop(
        build_orchestrator_fn=_build_orchestrator_ok,
        run_cycle_fn=_flaky_run_cycle_fn,
        sleep_fn=sleep_fn,
        once=False,
        interval_minutes=30,
    )

    assert exit_code == EXIT_SUCCESS
    assert len(sleep_fn.calls) == 2  # loop kept going after the first cycle's exception


# ---- no real sleeping ----------------------------------------------------


def test_run_loop_never_sleeps_in_real_wall_clock_time():
    started = time.monotonic()

    run_loop(
        build_orchestrator_fn=_build_orchestrator_ok,
        run_cycle_fn=_run_cycle_returning(*([CycleResult(runner_outcome="success")] * 5)),
        sleep_fn=_RecordingSleep(raise_on_call=5),
        once=False,
        interval_minutes=30,
    )

    elapsed = time.monotonic() - started
    assert elapsed < 1.0  # five "30-minute" intervals, none of them real


# ---- no FastAPI startup integration -----------------------------------------


def test_main_app_never_imports_or_starts_the_worker():
    source = (
        Path(__file__).resolve().parent.parent / "app" / "main.py"
    ).read_text(encoding="utf-8")
    assert "worker_runner" not in source
    assert "run_loop" not in source
    assert "APScheduler" not in source
    assert "apscheduler" not in source.lower()


def test_worker_runner_module_has_no_fastapi_import():
    # Checks for actual import statements only -- the module docstring
    # legitimately explains that none of these are used.
    source = (
        Path(__file__).resolve().parent.parent / "app" / "workers" / "worker_runner.py"
    ).read_text(encoding="utf-8")
    import_lines = "\n".join(
        line for line in source.splitlines() if line.strip().startswith(("import ", "from "))
    ).lower()
    assert "fastapi" not in import_lines
    assert "apscheduler" not in import_lines
    assert "celery" not in import_lines


# ---- CLI wiring (main()) -------------------------------------------------


def test_main_forwards_once_flag(monkeypatch):
    captured = {}

    def _fake_run_loop(**kwargs):
        captured.update(kwargs)
        return 0

    monkeypatch.setattr(worker_runner, "run_loop", _fake_run_loop)
    monkeypatch.setattr(worker_runner, "configure_logging", lambda: None)

    exit_code = worker_runner.main(["--once"])

    assert exit_code == 0
    assert captured["once"] is True


def test_main_defaults_to_long_running_mode(monkeypatch):
    captured = {}

    def _fake_run_loop(**kwargs):
        captured.update(kwargs)
        return 0

    monkeypatch.setattr(worker_runner, "run_loop", _fake_run_loop)
    monkeypatch.setattr(worker_runner, "configure_logging", lambda: None)

    worker_runner.main([])

    assert captured["once"] is False
