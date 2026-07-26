import time
from pathlib import Path

import pytest

from app.services.risk_evaluation_cycle_orchestrator import RiskEvaluationCycleResult
from app.workers import risk_evaluation_worker
from app.workers.risk_evaluation_worker import (
    EXIT_CONFIGURATION_FAILURE,
    EXIT_OPERATIONAL_FAILURE,
    EXIT_SHUTDOWN,
    EXIT_SUCCESS,
    ShutdownRequested,
    run_loop,
)

# ---- Runner tests only. Every side-effecting dependency (orchestrator
# construction, cycle execution, sleeping) is injected -- no real
# database, no real orchestrator, and no real sleeping anywhere in this
# file. Matches tests/test_worker_runner.py's own established convention.


class _FakeOrchestrator:
    """A placeholder object -- run_cycle_fn is injected separately in
    every test here, so this stub's own methods are never called."""


def _build_orchestrator_ok():
    return _FakeOrchestrator()


def _run_cycle_returning(*results: RiskEvaluationCycleResult):
    calls = {"n": 0, "kwargs": []}

    def _run_cycle_fn(orchestrator, **kwargs):
        index = min(calls["n"], len(results) - 1)
        calls["n"] += 1
        calls["kwargs"].append(kwargs)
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
        run_cycle_fn=_run_cycle_returning(RiskEvaluationCycleResult(runner_outcome="success")),
        sleep_fn=_RecordingSleep(),
        once=True,
        interval_minutes=30,
    )
    assert exit_code == EXIT_SUCCESS


def test_once_empty_success_exits_zero():
    exit_code = run_loop(
        build_orchestrator_fn=_build_orchestrator_ok,
        run_cycle_fn=_run_cycle_returning(
            RiskEvaluationCycleResult(runner_outcome="success", candidates_attempted=0)
        ),
        sleep_fn=_RecordingSleep(),
        once=True,
        interval_minutes=30,
    )
    assert exit_code == EXIT_SUCCESS


def test_once_skipped_already_running_exits_zero():
    # Deliberately different from app/workers/worker_runner.py's own
    # EXIT_ALREADY_RUNNING=3 -- this worker's exit-code contract reserves
    # 3 exclusively for a shutdown signal (approved Phase 3B3 CLI
    # contract, section 7).
    exit_code = run_loop(
        build_orchestrator_fn=_build_orchestrator_ok,
        run_cycle_fn=_run_cycle_returning(
            RiskEvaluationCycleResult(runner_outcome="skipped_already_running")
        ),
        sleep_fn=_RecordingSleep(),
        once=True,
        interval_minutes=30,
    )
    assert exit_code == EXIT_SUCCESS


def test_once_partial_failure_exits_one():
    exit_code = run_loop(
        build_orchestrator_fn=_build_orchestrator_ok,
        run_cycle_fn=_run_cycle_returning(RiskEvaluationCycleResult(runner_outcome="partial_failure")),
        sleep_fn=_RecordingSleep(),
        once=True,
        interval_minutes=30,
    )
    assert exit_code == EXIT_OPERATIONAL_FAILURE


def test_once_failed_exits_one():
    exit_code = run_loop(
        build_orchestrator_fn=_build_orchestrator_ok,
        run_cycle_fn=_run_cycle_returning(RiskEvaluationCycleResult(runner_outcome="failed")),
        sleep_fn=_RecordingSleep(),
        once=True,
        interval_minutes=30,
    )
    assert exit_code == EXIT_OPERATIONAL_FAILURE


def test_once_configuration_error_exits_two():
    exit_code = run_loop(
        build_orchestrator_fn=_build_orchestrator_ok,
        run_cycle_fn=_run_cycle_returning(RiskEvaluationCycleResult(runner_outcome="configuration_error")),
        sleep_fn=_RecordingSleep(),
        once=True,
        interval_minutes=30,
    )
    assert exit_code == EXIT_CONFIGURATION_FAILURE


# ---- --backfill behavior -------------------------------------------------


def test_backfill_runs_exactly_one_cycle_in_backfill_mode():
    run_cycle_fn = _run_cycle_returning(RiskEvaluationCycleResult(runner_outcome="success"))
    exit_code = run_loop(
        build_orchestrator_fn=_build_orchestrator_ok,
        run_cycle_fn=run_cycle_fn,
        sleep_fn=_RecordingSleep(),
        backfill=True,
        interval_minutes=30,
    )
    assert exit_code == EXIT_SUCCESS
    assert run_cycle_fn.calls["n"] == 1
    assert run_cycle_fn.calls["kwargs"][0]["mode"] == "backfill"


def test_once_uses_incremental_mode():
    run_cycle_fn = _run_cycle_returning(RiskEvaluationCycleResult(runner_outcome="success"))
    run_loop(
        build_orchestrator_fn=_build_orchestrator_ok,
        run_cycle_fn=run_cycle_fn,
        sleep_fn=_RecordingSleep(),
        once=True,
        interval_minutes=30,
    )
    assert run_cycle_fn.calls["kwargs"][0]["mode"] == "incremental"


def test_backfill_forwards_max_hotspots():
    run_cycle_fn = _run_cycle_returning(RiskEvaluationCycleResult(runner_outcome="success"))
    run_loop(
        build_orchestrator_fn=_build_orchestrator_ok,
        run_cycle_fn=run_cycle_fn,
        sleep_fn=_RecordingSleep(),
        backfill=True,
        interval_minutes=30,
        max_hotspots=5000,
    )
    assert run_cycle_fn.calls["kwargs"][0]["max_hotspots"] == 5000


def test_backfill_forwards_batch_size():
    run_cycle_fn = _run_cycle_returning(RiskEvaluationCycleResult(runner_outcome="success"))
    run_loop(
        build_orchestrator_fn=_build_orchestrator_ok,
        run_cycle_fn=run_cycle_fn,
        sleep_fn=_RecordingSleep(),
        backfill=True,
        interval_minutes=30,
        batch_size=77,
    )
    assert run_cycle_fn.calls["kwargs"][0]["batch_size"] == 77


# ---- invalid CLI arguments -------------------------------------------------


def test_once_and_backfill_together_is_invalid():
    build_calls = []

    def _build():
        build_calls.append(1)
        return _FakeOrchestrator()

    exit_code = run_loop(
        build_orchestrator_fn=_build,
        run_cycle_fn=_run_cycle_returning(RiskEvaluationCycleResult(runner_outcome="success")),
        sleep_fn=_RecordingSleep(),
        once=True,
        backfill=True,
        interval_minutes=30,
    )

    assert exit_code == EXIT_CONFIGURATION_FAILURE
    assert build_calls == []


def test_invalid_interval_exits_two_without_building_orchestrator():
    build_calls = []

    def _build():
        build_calls.append(1)
        return _FakeOrchestrator()

    exit_code = run_loop(
        build_orchestrator_fn=_build,
        run_cycle_fn=_run_cycle_returning(RiskEvaluationCycleResult(runner_outcome="success")),
        sleep_fn=_RecordingSleep(),
        once=True,
        interval_minutes=0,
    )

    assert exit_code == EXIT_CONFIGURATION_FAILURE
    assert build_calls == []


def test_negative_interval_exits_two():
    exit_code = run_loop(
        build_orchestrator_fn=_build_orchestrator_ok,
        run_cycle_fn=_run_cycle_returning(RiskEvaluationCycleResult(runner_outcome="success")),
        sleep_fn=_RecordingSleep(),
        once=True,
        interval_minutes=-5,
    )
    assert exit_code == EXIT_CONFIGURATION_FAILURE


def test_zero_batch_size_exits_two():
    exit_code = run_loop(
        build_orchestrator_fn=_build_orchestrator_ok,
        run_cycle_fn=_run_cycle_returning(RiskEvaluationCycleResult(runner_outcome="success")),
        sleep_fn=_RecordingSleep(),
        once=True,
        interval_minutes=30,
        batch_size=0,
    )
    assert exit_code == EXIT_CONFIGURATION_FAILURE


def test_negative_batch_size_exits_two():
    exit_code = run_loop(
        build_orchestrator_fn=_build_orchestrator_ok,
        run_cycle_fn=_run_cycle_returning(RiskEvaluationCycleResult(runner_outcome="success")),
        sleep_fn=_RecordingSleep(),
        once=True,
        interval_minutes=30,
        batch_size=-1,
    )
    assert exit_code == EXIT_CONFIGURATION_FAILURE


def test_zero_max_hotspots_exits_two():
    exit_code = run_loop(
        build_orchestrator_fn=_build_orchestrator_ok,
        run_cycle_fn=_run_cycle_returning(RiskEvaluationCycleResult(runner_outcome="success")),
        sleep_fn=_RecordingSleep(),
        once=True,
        interval_minutes=30,
        max_hotspots=0,
    )
    assert exit_code == EXIT_CONFIGURATION_FAILURE


def test_orchestrator_build_failure_exits_two():
    def _build_that_fails():
        raise RuntimeError("simulated database-safety failure: password=hunter2")

    exit_code = run_loop(
        build_orchestrator_fn=_build_that_fails,
        run_cycle_fn=_run_cycle_returning(RiskEvaluationCycleResult(runner_outcome="success")),
        sleep_fn=_RecordingSleep(),
        once=True,
        interval_minutes=30,
    )
    assert exit_code == EXIT_CONFIGURATION_FAILURE


# ---- long-running sequential behavior -----------------------------------


def test_long_running_loop_runs_multiple_cycles_sequentially():
    run_cycle_fn = _run_cycle_returning(
        RiskEvaluationCycleResult(runner_outcome="success"),
        RiskEvaluationCycleResult(runner_outcome="success"),
        RiskEvaluationCycleResult(runner_outcome="success"),
    )
    sleep_fn = _RecordingSleep(raise_on_call=3)

    exit_code = run_loop(
        build_orchestrator_fn=_build_orchestrator_ok,
        run_cycle_fn=run_cycle_fn,
        sleep_fn=sleep_fn,
        once=False,
        interval_minutes=30,
    )

    assert exit_code == EXIT_SHUTDOWN
    assert run_cycle_fn.calls["n"] == 3
    assert len(sleep_fn.calls) == 3
    assert all(seconds == 30 * 60 for seconds in sleep_fn.calls)


def test_no_overlapping_cycles_only_one_run_cycle_fn_call_in_flight():
    active = {"count": 0, "max_seen": 0}

    def _run_cycle_fn(orchestrator, **kwargs):
        active["count"] += 1
        active["max_seen"] = max(active["max_seen"], active["count"])
        active["count"] -= 1
        return RiskEvaluationCycleResult(runner_outcome="success")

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
# Unlike app/workers/worker_runner.py, the shutdown handler is installed
# in every mode here (including --once/--backfill), and every shutdown
# path returns EXIT_SHUTDOWN (3) unconditionally.


def test_shutdown_during_sleep_exits_three():
    sleep_fn = _RecordingSleep(raise_on_call=1)

    exit_code = run_loop(
        build_orchestrator_fn=_build_orchestrator_ok,
        run_cycle_fn=_run_cycle_returning(RiskEvaluationCycleResult(runner_outcome="success")),
        sleep_fn=sleep_fn,
        once=False,
        interval_minutes=30,
    )

    assert exit_code == EXIT_SHUTDOWN


def test_shutdown_during_long_running_cycle_exits_three():
    def _run_cycle_fn(orchestrator, **kwargs):
        raise ShutdownRequested()

    exit_code = run_loop(
        build_orchestrator_fn=_build_orchestrator_ok,
        run_cycle_fn=_run_cycle_fn,
        sleep_fn=_RecordingSleep(),
        once=False,
        interval_minutes=30,
    )

    assert exit_code == EXIT_SHUTDOWN


def test_shutdown_during_once_cycle_exits_three():
    def _run_cycle_fn(orchestrator, **kwargs):
        raise ShutdownRequested()

    exit_code = run_loop(
        build_orchestrator_fn=_build_orchestrator_ok,
        run_cycle_fn=_run_cycle_fn,
        sleep_fn=_RecordingSleep(),
        once=True,
        interval_minutes=30,
    )

    assert exit_code == EXIT_SHUTDOWN


def test_shutdown_during_backfill_cycle_exits_three():
    def _run_cycle_fn(orchestrator, **kwargs):
        raise ShutdownRequested()

    exit_code = run_loop(
        build_orchestrator_fn=_build_orchestrator_ok,
        run_cycle_fn=_run_cycle_fn,
        sleep_fn=_RecordingSleep(),
        backfill=True,
        interval_minutes=30,
    )

    assert exit_code == EXIT_SHUTDOWN


def test_unexpected_exception_during_long_running_cycle_continues_the_loop():
    def _flaky_run_cycle_fn(orchestrator, _state={"n": 0}, **kwargs):
        _state["n"] += 1
        if _state["n"] == 1:
            raise RuntimeError("simulated transient failure")
        return RiskEvaluationCycleResult(runner_outcome="success")

    sleep_fn = _RecordingSleep(raise_on_call=2)

    exit_code = run_loop(
        build_orchestrator_fn=_build_orchestrator_ok,
        run_cycle_fn=_flaky_run_cycle_fn,
        sleep_fn=sleep_fn,
        once=False,
        interval_minutes=30,
    )

    assert exit_code == EXIT_SHUTDOWN
    assert len(sleep_fn.calls) == 2


# ---- no real sleeping ----------------------------------------------------


def test_run_loop_never_sleeps_in_real_wall_clock_time():
    started = time.monotonic()

    run_loop(
        build_orchestrator_fn=_build_orchestrator_ok,
        run_cycle_fn=_run_cycle_returning(*([RiskEvaluationCycleResult(runner_outcome="success")] * 5)),
        sleep_fn=_RecordingSleep(raise_on_call=5),
        once=False,
        interval_minutes=30,
    )

    elapsed = time.monotonic() - started
    assert elapsed < 1.0


# ---- no FastAPI startup integration / no forbidden queue tech -----------


def test_main_app_never_imports_or_starts_the_worker():
    source = (Path(__file__).resolve().parent.parent / "app" / "main.py").read_text(encoding="utf-8")
    assert "risk_evaluation_worker" not in source
    assert "APScheduler" not in source
    assert "apscheduler" not in source.lower()


def test_worker_runner_never_imports_this_worker():
    # The FIRMS ingestion worker (app/workers/worker_runner.py) never
    # embeds or imports this dedicated worker (approved Phase 3B3
    # architecture decision 1).
    source = (
        Path(__file__).resolve().parent.parent / "app" / "workers" / "worker_runner.py"
    ).read_text(encoding="utf-8")
    assert "risk_evaluation_worker" not in source


def test_risk_evaluation_worker_module_has_no_forbidden_import():
    source = (
        Path(__file__).resolve().parent.parent / "app" / "workers" / "risk_evaluation_worker.py"
    ).read_text(encoding="utf-8")
    import_lines = "\n".join(
        line for line in source.splitlines() if line.strip().startswith(("import ", "from "))
    ).lower()
    assert "fastapi" not in import_lines
    assert "apscheduler" not in import_lines
    assert "celery" not in import_lines
    assert "redis" not in import_lines
    assert "worker_runner" not in import_lines


# ---- CLI wiring (main()) -------------------------------------------------


def test_main_forwards_once_flag(monkeypatch):
    captured = {}

    def _fake_run_loop(**kwargs):
        captured.update(kwargs)
        return 0

    monkeypatch.setattr(risk_evaluation_worker, "run_loop", _fake_run_loop)
    monkeypatch.setattr(risk_evaluation_worker, "configure_logging", lambda: None)

    exit_code = risk_evaluation_worker.main(["--once"])

    assert exit_code == 0
    assert captured["once"] is True
    assert captured["backfill"] is False


def test_main_forwards_backfill_flag(monkeypatch):
    captured = {}

    def _fake_run_loop(**kwargs):
        captured.update(kwargs)
        return 0

    monkeypatch.setattr(risk_evaluation_worker, "run_loop", _fake_run_loop)
    monkeypatch.setattr(risk_evaluation_worker, "configure_logging", lambda: None)

    risk_evaluation_worker.main(["--backfill", "--max-hotspots", "1000", "--batch-size", "50"])

    assert captured["backfill"] is True
    assert captured["max_hotspots"] == 1000
    assert captured["batch_size"] == 50


def test_main_defaults_to_long_running_incremental_mode(monkeypatch):
    captured = {}

    def _fake_run_loop(**kwargs):
        captured.update(kwargs)
        return 0

    monkeypatch.setattr(risk_evaluation_worker, "run_loop", _fake_run_loop)
    monkeypatch.setattr(risk_evaluation_worker, "configure_logging", lambda: None)

    risk_evaluation_worker.main([])

    assert captured["once"] is False
    assert captured["backfill"] is False
