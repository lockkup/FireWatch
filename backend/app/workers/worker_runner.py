"""Automated FIRMS ingestion scheduler worker (Phase 2.8A -- Automated
FIRMS Ingestion Orchestration and Worker Runner).

Usage (from D:\\FireWatch\\backend):

    python -m app.workers.worker_runner            # long-running interval loop
    python -m app.workers.worker_runner --once      # exactly one cycle, then exit

No FastAPI startup scheduler, no APScheduler, no Celery/Redis/queue, and
no OS cron dependency inside this module's own interval behavior -- the
long-running loop is a plain, sequential, in-process wait loop. Cycles
never overlap within one process: the next interval's wait only begins
after the previous cycle has fully finished (there is exactly one
`asyncio.run(...)` call in flight at a time).

Exit codes (--once; the long-running loop only exits via shutdown,
always 0):
    0  cycle completed successfully, provider disabled, or no eligible
       monitoring area
    1  the cycle ran but ended partial_failure or failed (also used if
       an unexpected exception or shutdown interrupted an in-flight
       --once cycle)
    2  invalid configuration, database-safety failure, or another
       startup failure
    3  cycle skipped because another non-stale worker already owns the
       claim

Never prints a secret or raw exception -- only an exception's type name
and the already-safe categorical fields on CycleResult (see
app/services/hotspot_ingestion_orchestrator.py).
"""

import argparse
import asyncio
import logging
import signal
import sys
import time
from typing import Callable

from app.core.config import get_settings
from app.core.database import assert_firewatch_database, get_session_factory
from app.core.logging_config import configure_logging
from app.services.hotspot_ingestion_orchestrator import CycleResult, HotspotIngestionOrchestrator

logger = logging.getLogger(__name__)

EXIT_SUCCESS = 0
EXIT_OPERATIONAL_FAILURE = 1
EXIT_CONFIGURATION_FAILURE = 2
EXIT_ALREADY_RUNNING = 3

_OUTCOME_TO_EXIT_CODE = {
    "success": EXIT_SUCCESS,
    "partial_failure": EXIT_OPERATIONAL_FAILURE,
    "failed": EXIT_OPERATIONAL_FAILURE,
    "skipped_already_running": EXIT_ALREADY_RUNNING,
    "configuration_error": EXIT_CONFIGURATION_FAILURE,
}


class ShutdownRequested(Exception):
    """Raised by the installed SIGINT/SIGTERM handler to unwind the loop
    cleanly. Most shutdowns happen while the loop is waiting between
    cycles, when is_running is already False, so "never leave
    is_running=true after a handled shutdown" holds trivially for the
    common case. A shutdown that interrupts an in-flight cycle's FIRMS
    request is a known, accepted limitation (see the module docstring
    and the Phase 2.8A final report) -- the existing stale-claim
    recovery threshold (app/repositories/provider_sync_status_repository.py)
    reclaims that abandoned claim on a later cycle regardless.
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


def build_orchestrator() -> HotspotIngestionOrchestrator:
    """Small, independently-testable factory wiring the real
    settings/session/orchestrator together -- the only place run_loop()
    touches a real database configuration."""
    settings = get_settings()
    assert_firewatch_database(settings)
    session_factory = get_session_factory(settings)
    db = session_factory()
    return HotspotIngestionOrchestrator(db, settings=settings)


async def run_one_cycle(orchestrator: HotspotIngestionOrchestrator) -> CycleResult:
    return await orchestrator.run_cycle()


def _safe_summary(result: CycleResult) -> str:
    """A short, already-safe operational line -- CycleResult's own
    fields are categorical/numeric only; per-unit summaries were
    already sanitized in the orchestrator."""
    return (
        f"outcome={result.runner_outcome} attempted={result.units_attempted} "
        f"succeeded={result.units_succeeded} failed={result.units_failed}"
    )


def run_loop(
    *,
    build_orchestrator_fn: Callable[[], HotspotIngestionOrchestrator] = build_orchestrator,
    run_cycle_fn: Callable = run_one_cycle,
    sleep_fn: Callable[[float], None] = time.sleep,
    once: bool = False,
    interval_minutes: int | None = None,
) -> int:
    """The actual loop. Every side-effecting dependency is injectable so
    automated tests never perform real I/O, never touch a real
    database, and never actually sleep."""
    effective_interval_minutes = (
        get_settings().HOTSPOT_FETCH_INTERVAL_MINUTES if interval_minutes is None else interval_minutes
    )
    if effective_interval_minutes <= 0:
        logger.error("HOTSPOT_FETCH_INTERVAL_MINUTES must be positive; refusing to start.")
        return EXIT_CONFIGURATION_FAILURE

    try:
        orchestrator = build_orchestrator_fn()
    except Exception as exc:
        # Never the raw exception text -- only its type, which cannot
        # itself carry a credential, URL, or database detail.
        logger.error("Startup failed (%s); refusing to run.", type(exc).__name__)
        return EXIT_CONFIGURATION_FAILURE

    if not once:
        install_shutdown_handler()

    while True:
        try:
            result = asyncio.run(run_cycle_fn(orchestrator))
            logger.info(_safe_summary(result))
            exit_code = _OUTCOME_TO_EXIT_CODE.get(result.runner_outcome, EXIT_OPERATIONAL_FAILURE)
        except ShutdownRequested:
            logger.info("Shutdown requested during cycle execution; exiting.")
            return EXIT_OPERATIONAL_FAILURE if once else EXIT_SUCCESS
        except Exception as exc:
            logger.error("Cycle failed unexpectedly (%s).", type(exc).__name__)
            exit_code = EXIT_OPERATIONAL_FAILURE

        if once:
            return exit_code

        try:
            sleep_fn(effective_interval_minutes * 60)
        except ShutdownRequested:
            logger.info("Shutdown requested; exiting cleanly.")
            return EXIT_SUCCESS


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="FireWatch automated FIRMS ingestion worker.")
    parser.add_argument(
        "--once", action="store_true", help="Run exactly one fetch/import cycle, then exit."
    )
    args = parser.parse_args(argv)

    configure_logging()
    return run_loop(once=args.once)


if __name__ == "__main__":
    sys.exit(main())
