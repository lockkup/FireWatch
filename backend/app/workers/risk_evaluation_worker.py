"""Dedicated risk-evaluation worker and backfill entry point (Phase 3B3
-- Risk Evaluation Worker and Backfill).

Usage (from D:\\FireWatch\\backend):

    python -m app.workers.risk_evaluation_worker              # long-running interval loop, incremental mode
    python -m app.workers.risk_evaluation_worker --once        # exactly one incremental cycle, then exit
    python -m app.workers.risk_evaluation_worker --backfill    # one backfill sweep of all eligible hotspots, then exit
    python -m app.workers.risk_evaluation_worker --backfill --max-hotspots 5000

A dedicated, standalone worker -- never embedded in or imported by
app/workers/worker_runner.py (the FIRMS ingestion worker), never started
automatically from the application's own startup, and built without
APScheduler, Celery, Redis, or any distributed queue. The long-running loop is a plain, sequential,
in-process wait loop: cycles never overlap within one process (there is
exactly one run_cycle_fn(...) call in flight at a time, and the next
interval's wait only begins after the previous cycle has fully
finished). Unlike the FIRMS worker, every step here is synchronous --
this worker performs no network I/O of its own (HotspotRiskEvaluationService
only reads/writes the database), so no asyncio is used anywhere in this
module.

Exit codes (--once/--backfill; the long-running loop only exits via
shutdown or a startup failure):
    0  a cycle completed successfully (including an empty candidate
       set), or was skipped because another non-stale claim already
       owns the worker row
    1  the cycle ran but ended partial_failure or failed (also used if
       an unexpected exception interrupted an in-flight cycle)
    2  invalid configuration (mutually-exclusive/invalid CLI arguments,
       a non-positive --batch-size/--interval-minutes/--max-hotspots,
       a database-safety failure, another startup failure, or a
       missing/invalid active risk-scoring policy discovered at the
       start of a claimed cycle)
    3  a clean SIGINT/SIGTERM shutdown -- always this code, in every
       mode, regardless of whether the signal arrived mid-cycle or
       while sleeping between cycles

Never prints a secret or raw exception -- only an exception's type name
and the already-safe categorical/numeric fields on RiskEvaluationCycleResult
(see app/services/risk_evaluation_cycle_orchestrator.py).
"""

import argparse
import logging
import signal
import sys
import time
from typing import Callable

from app.core.config import get_settings
from app.core.database import assert_firewatch_database, get_session_factory
from app.core.logging_config import configure_logging
from app.services.risk_evaluation_cycle_orchestrator import (
    EvaluationMode,
    RiskEvaluationCycleOrchestrator,
    RiskEvaluationCycleResult,
)

logger = logging.getLogger(__name__)

EXIT_SUCCESS = 0
EXIT_OPERATIONAL_FAILURE = 1
EXIT_CONFIGURATION_FAILURE = 2
EXIT_SHUTDOWN = 3

# "skipped_already_running" maps to EXIT_SUCCESS here -- a deliberate
# divergence from app/workers/worker_runner.py's EXIT_ALREADY_RUNNING=3,
# since this worker's own exit-code contract reserves 3 exclusively for
# a clean SIGINT/SIGTERM shutdown (approved Phase 3B3 CLI contract,
# section 7).
_OUTCOME_TO_EXIT_CODE = {
    "success": EXIT_SUCCESS,
    "skipped_already_running": EXIT_SUCCESS,
    "partial_failure": EXIT_OPERATIONAL_FAILURE,
    "failed": EXIT_OPERATIONAL_FAILURE,
    "configuration_error": EXIT_CONFIGURATION_FAILURE,
}


class ShutdownRequested(Exception):
    """Raised by the installed SIGINT/SIGTERM handler to unwind the loop
    cleanly. Unlike app/workers/worker_runner.py's identical-looking
    exception, this worker installs the handler in every mode (--once
    and --backfill included, not just the long-running loop) -- a
    --backfill sweep over many hotspots can run long enough that a
    clean interrupt matters just as much as it does in loop mode.

    Because every step in this worker is synchronous database work (no
    blocking network I/O), RiskEvaluationCycleOrchestrator.run_cycle()'s
    own generic `except Exception` already finalizes the
    risk_evaluation_worker_status claim (is_running -> False) before
    re-raising, regardless of whether the exception was a genuine
    failure or this shutdown signal -- there is no known
    "shutdown mid-network-call leaves an abandoned claim" gap here the
    way there is in the FIRMS worker (see that module's own docstring).
    """


def _default_signal_handler(signum, frame) -> None:
    raise ShutdownRequested()


def install_shutdown_handler(handler: Callable = _default_signal_handler) -> None:
    signal.signal(signal.SIGINT, handler)
    try:
        signal.signal(signal.SIGTERM, handler)
    except (AttributeError, ValueError):
        # SIGTERM is unavailable on some platforms/thread contexts --
        # Ctrl+C (SIGINT) is still handled either way.
        pass


def build_orchestrator() -> RiskEvaluationCycleOrchestrator:
    """Small, independently-testable factory wiring the real
    settings/session/orchestrator together -- the only place run_loop()
    touches a real database configuration. Never reads, prints, or
    otherwise touches backend/.env directly -- get_settings()/
    assert_firewatch_database() are the same existing safety-checked
    path every other entry point in this project already uses."""
    settings = get_settings()
    assert_firewatch_database(settings)
    session_factory = get_session_factory(settings)
    db = session_factory()
    return RiskEvaluationCycleOrchestrator(db, settings=settings)


def run_one_cycle(
    orchestrator: RiskEvaluationCycleOrchestrator,
    *,
    mode: EvaluationMode,
    batch_size: int,
    max_hotspots: int | None,
) -> RiskEvaluationCycleResult:
    return orchestrator.run_cycle(mode=mode, batch_size=batch_size, max_hotspots=max_hotspots)


def _safe_summary(result: RiskEvaluationCycleResult) -> str:
    """A short, already-safe operational line -- RiskEvaluationCycleResult's
    own fields are categorical/numeric only."""
    return (
        f"outcome={result.runner_outcome} attempted={result.candidates_attempted} "
        f"succeeded={result.candidates_succeeded} failed={result.candidates_failed}"
    )


def run_loop(
    *,
    build_orchestrator_fn: Callable[[], RiskEvaluationCycleOrchestrator] = build_orchestrator,
    run_cycle_fn: Callable = run_one_cycle,
    sleep_fn: Callable[[float], None] = time.sleep,
    once: bool = False,
    backfill: bool = False,
    batch_size: int | None = None,
    interval_minutes: int | None = None,
    max_hotspots: int | None = None,
) -> int:
    """The actual loop. Every side-effecting dependency is injectable so
    automated tests never perform real I/O, never touch a real
    database, and never actually sleep. All numeric arguments are
    validated before build_orchestrator_fn() is ever called (approved
    Phase 3B3 CLI contract, section 7)."""
    if once and backfill:
        logger.error("--once and --backfill are mutually exclusive; refusing to start.")
        return EXIT_CONFIGURATION_FAILURE

    effective_interval_minutes = (
        get_settings().RISK_EVALUATION_INTERVAL_MINUTES if interval_minutes is None else interval_minutes
    )
    if effective_interval_minutes <= 0:
        logger.error("--interval-minutes must be positive; refusing to start.")
        return EXIT_CONFIGURATION_FAILURE

    effective_batch_size = (
        get_settings().RISK_EVALUATION_BATCH_SIZE if batch_size is None else batch_size
    )
    if effective_batch_size <= 0:
        logger.error("--batch-size must be positive; refusing to start.")
        return EXIT_CONFIGURATION_FAILURE

    if max_hotspots is not None and max_hotspots <= 0:
        logger.error("--max-hotspots must be positive when supplied; refusing to start.")
        return EXIT_CONFIGURATION_FAILURE

    try:
        orchestrator = build_orchestrator_fn()
    except Exception as exc:
        # Never the raw exception text -- only its type, which cannot
        # itself carry a credential, URL, or database detail.
        logger.error("Startup failed (%s); refusing to run.", type(exc).__name__)
        return EXIT_CONFIGURATION_FAILURE

    run_once_only = once or backfill
    mode: EvaluationMode = "backfill" if backfill else "incremental"

    # Installed in every mode, including --once/--backfill -- a
    # --backfill sweep in particular can run long enough that clean
    # interruption matters (see ShutdownRequested's own docstring).
    install_shutdown_handler()

    while True:
        try:
            result = run_cycle_fn(
                orchestrator, mode=mode, batch_size=effective_batch_size, max_hotspots=max_hotspots
            )
            logger.info(_safe_summary(result))
            exit_code = _OUTCOME_TO_EXIT_CODE.get(result.runner_outcome, EXIT_OPERATIONAL_FAILURE)
        except ShutdownRequested:
            logger.info("Shutdown requested during cycle execution; exiting.")
            return EXIT_SHUTDOWN
        except Exception as exc:
            logger.error("Cycle failed unexpectedly (%s).", type(exc).__name__)
            exit_code = EXIT_OPERATIONAL_FAILURE

        if run_once_only:
            return exit_code

        try:
            sleep_fn(effective_interval_minutes * 60)
        except ShutdownRequested:
            logger.info("Shutdown requested; exiting cleanly.")
            return EXIT_SHUTDOWN


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="FireWatch dedicated risk-evaluation worker.")
    parser.add_argument(
        "--once", action="store_true", help="Run exactly one incremental evaluation cycle, then exit."
    )
    parser.add_argument(
        "--backfill",
        action="store_true",
        help="Re-evaluate all eligible hotspots in deterministic batches, then exit.",
    )
    parser.add_argument("--batch-size", type=int, default=None, help="Candidates selected per batch.")
    parser.add_argument(
        "--interval-minutes", type=int, default=None, help="Minutes between long-running-loop cycles."
    )
    parser.add_argument(
        "--max-hotspots",
        type=int,
        default=None,
        help="Optional bound on total hotspots processed in this run (--once/--backfill).",
    )
    args = parser.parse_args(argv)

    configure_logging()
    return run_loop(
        once=args.once,
        backfill=args.backfill,
        batch_size=args.batch_size,
        interval_minutes=args.interval_minutes,
        max_hotspots=args.max_hotspots,
    )


if __name__ == "__main__":
    sys.exit(main())
