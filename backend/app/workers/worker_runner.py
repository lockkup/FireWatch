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
from app.core.logging_config import configure_logging, log_event, log_safe_exception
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


def _close_session_safely(orchestrator: HotspotIngestionOrchestrator, *, rollback_first: bool) -> None:
    """Closes the orchestrator's Session exactly once, so no Session
    ever survives across a worker sleep interval or gets reused by a
    later cycle (Phase 6.1D -- Worker Reliability Hardening).

    Uses getattr(..., None) rather than assuming every orchestrator
    exposes a Session -- a test double (e.g. a bare stand-in object with
    no `_db` attribute) is safely a no-op here, never an AttributeError.
    HotspotIngestionOrchestrator.run_cycle() already rolls back its own
    Session internally for any exception it catches itself; rollback_first
    here is a defensive second layer only for the narrow window an
    exception could escape from outside that internal try/except (e.g. a
    failure in an early commit before the cycle's own try block begins) --
    rolling back an already-rolled-back Session is a safe no-op.

    Never lets a rollback or close failure replace the original cycle
    outcome/exception -- both are individually guarded and reported only
    through the existing Phase 6.1C safe exception helper, under a
    distinct event name from the five required lifecycle events."""
    db = getattr(orchestrator, "_db", None)
    if db is None:
        return

    if rollback_first:
        try:
            db.rollback()
        except Exception as exc:
            log_safe_exception(logger, "worker.session.rollback_failed", exc)

    try:
        db.close()
    except Exception as exc:
        log_safe_exception(logger, "worker.session.close_failed", exc)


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
    database, and never actually sleep.

    Phase 6.1D -- Worker Reliability Hardening: build_orchestrator_fn is
    called once before the loop exactly as before this phase -- a
    failure there is still a startup/configuration failure, mapped to
    EXIT_CONFIGURATION_FAILURE before the loop is ever entered, and
    install_shutdown_handler()'s placement is unchanged. It is then
    called again after every completed cycle's sleep (never before or
    during sleep), so each cycle always runs against a freshly
    constructed Session from the same cached session factory -- never
    one carried across a sleep interval, and never one reused after a
    failed cycle. The current cycle's Session is always closed (rolled
    back first if a transaction may still be active) before the loop
    either sleeps or returns -- see _close_session_safely(). No cycle's
    database mutation is ever automatically retried; only individual
    FIRMS HTTP attempts retry, entirely inside FirmsClient."""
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

    log_event(logger, "worker.started", "worker started")

    if not once:
        install_shutdown_handler()

    while True:
        exit_code = EXIT_OPERATIONAL_FAILURE

        if orchestrator is None:
            # The post-sleep rebuild for this iteration already failed
            # (see the bottom of the previous iteration below) -- already
            # logged as worker.cycle.failed there; there is no Session to
            # run a cycle against, and nothing here is retried.
            pass
        else:
            try:
                result = asyncio.run(run_cycle_fn(orchestrator))
                logger.info(_safe_summary(result))
                log_event(logger, "worker.cycle.completed", "worker cycle completed")
                exit_code = _OUTCOME_TO_EXIT_CODE.get(result.runner_outcome, EXIT_OPERATIONAL_FAILURE)
                _close_session_safely(orchestrator, rollback_first=False)
            except ShutdownRequested:
                _close_session_safely(orchestrator, rollback_first=True)
                logger.info("Shutdown requested during cycle execution; exiting.")
                log_event(logger, "worker.stopped", "worker stopped")
                return EXIT_OPERATIONAL_FAILURE if once else EXIT_SUCCESS
            except Exception as exc:
                logger.error("Cycle failed unexpectedly (%s).", type(exc).__name__)
                log_safe_exception(logger, "worker.cycle.failed", exc)
                exit_code = EXIT_OPERATIONAL_FAILURE
                _close_session_safely(orchestrator, rollback_first=True)

        log_event(logger, "worker.heartbeat", "worker heartbeat")

        if once:
            log_event(logger, "worker.stopped", "worker stopped")
            return exit_code

        try:
            sleep_fn(effective_interval_minutes * 60)
        except ShutdownRequested:
            logger.info("Shutdown requested; exiting cleanly.")
            log_event(logger, "worker.stopped", "worker stopped")
            return EXIT_SUCCESS

        try:
            orchestrator = build_orchestrator_fn()
        except Exception as exc:
            logger.error("Cycle failed unexpectedly (%s).", type(exc).__name__)
            log_safe_exception(logger, "worker.cycle.failed", exc)
            orchestrator = None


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
