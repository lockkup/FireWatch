"""One-cycle NASA FIRMS ingestion orchestration (Phase 2.8A -- Automated
FIRMS Ingestion Orchestration and Worker Runner).

Ties together already-existing, already-tested building blocks without
duplicating any of their logic:

- FirmsClient (Phase 2.2) for the actual HTTP fetch -- retry/timeout/
  safe-error behavior all reused unchanged.
- HotspotImportService (Phase 2.3) for persistence -- this service
  already owns its own commit/rollback transactions completely; this
  orchestrator never wraps it in an outer transaction and never calls
  db.commit()/db.rollback() around it.
- MonitoringAreaRepository.list_active_with_boundary() (Phase 2.6) for
  deterministic area selection.
- app/utils/firms_bbox.py (Phase 2.8A) for boundary -> BoundingBox.

This orchestrator's own transaction responsibility is limited entirely
to provider_sync_status: the atomic claim is committed before any
network work begins, a heartbeat is committed after every completed
monitoring-area/source unit, and the final status is committed
independently afterward -- never nested inside HotspotImportService's
own transactions.

Never assigns monitoring_area_id or is_within_monitoring_scope on a
satellite_hotspot row -- unchanged since Phase 2.3/2.6. Never touches
monitoring_zone geometry (a Phase 2.7 concept).
"""

from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from typing import Literal

from sqlalchemy.orm import Session

from app.core.config import Settings, get_settings
from app.core.constants import (
    PROVIDER_SYNC_STALE_THRESHOLD_MINIMUM_MINUTES,
    PROVIDER_SYNC_STALE_THRESHOLD_MULTIPLIER,
)
from app.core.database import assert_firewatch_database
from app.integrations.firms.client import PROVIDER_NAME, FirmsClient, parse_firms_sources
from app.integrations.firms.exceptions import FirmsConfigurationError, FirmsError
from app.models.monitoring_area import MonitoringArea
from app.repositories.monitoring_area_repository import MonitoringAreaRepository
from app.repositories.provider_sync_status_repository import ProviderSyncStatusRepository
from app.services.hotspot_exceptions import HotspotImportError
from app.services.hotspot_import_service import HotspotImportService
from app.utils.firms_bbox import BoundingBoxDerivationError, derive_bounding_box

# The runner's exit-code mapping (see app/workers/worker_runner.py) is
# broader than provider_sync_status.last_status's own CHECK-constrained
# values ('success'/'partial_failure'/'failed') -- "skipped_already_running"
# and "configuration_error" are never written to that column; they only
# ever appear on CycleResult.runner_outcome.
RunnerOutcome = Literal[
    "success", "partial_failure", "failed", "skipped_already_running", "configuration_error"
]


def _now_naive_utc() -> datetime:
    return datetime.now(timezone.utc).replace(tzinfo=None)


def _stale_threshold_minutes(interval_minutes: int) -> int:
    return max(
        interval_minutes * PROVIDER_SYNC_STALE_THRESHOLD_MULTIPLIER,
        PROVIDER_SYNC_STALE_THRESHOLD_MINIMUM_MINUTES,
    )


@dataclass(frozen=True)
class UnitOutcome:
    """One (monitoring_area, source) attempt's safe, categorical result
    -- summary is always a short, already-safe string (an exception
    class name or an existing safe message), never a raw exception,
    URL, credential, or CSV payload."""

    monitoring_area_id: int
    source: str
    succeeded: bool
    summary: str


@dataclass(frozen=True)
class CycleResult:
    runner_outcome: RunnerOutcome
    units_attempted: int = 0
    units_succeeded: int = 0
    units_failed: int = 0
    outcomes: list[UnitOutcome] = field(default_factory=list)


class HotspotIngestionOrchestrator:
    """Orchestrates exactly one ingestion cycle. Stateless across calls
    -- construct fresh (or reuse) per cycle; run_cycle() is safe to call
    repeatedly."""

    def __init__(
        self,
        db: Session,
        *,
        settings: Settings | None = None,
        provider_sync_status_repository: ProviderSyncStatusRepository | None = None,
        monitoring_area_repository: MonitoringAreaRepository | None = None,
        firms_client: FirmsClient | None = None,
        hotspot_import_service: HotspotImportService | None = None,
        now_fn=_now_naive_utc,
    ) -> None:
        self._db = db
        self._settings = settings or get_settings()
        self._sync_status = provider_sync_status_repository or ProviderSyncStatusRepository(db)
        self._monitoring_areas = monitoring_area_repository or MonitoringAreaRepository(db)
        self._firms_client = firms_client or FirmsClient(self._settings)
        self._hotspot_import = hotspot_import_service or HotspotImportService(db)
        self._now_fn = now_fn

    async def run_cycle(self) -> CycleResult:
        # Explicitly uses this orchestrator's own (possibly injected, in
        # tests) settings -- never the process-wide get_settings()
        # cache, which a test double must not have to depend on.
        assert_firewatch_database(self._settings)

        now = self._now_fn()
        provider_row = self._sync_status.initialize_if_absent(PROVIDER_NAME)
        is_enabled = provider_row.is_enabled
        previous_last_success_at = provider_row.last_success_at
        previous_consecutive_failures = provider_row.consecutive_failures

        if not is_enabled:
            self._db.commit()
            self._finalize(
                now=now,
                last_status="success",
                last_success_at=previous_last_success_at,
                consecutive_failures=0,
            )
            return CycleResult(runner_outcome="success")

        stale_minutes = _stale_threshold_minutes(self._settings.HOTSPOT_FETCH_INTERVAL_MINUTES)
        stale_before = now - timedelta(minutes=stale_minutes)
        claimed = self._sync_status.try_claim(PROVIDER_NAME, now=now, stale_before=stale_before)
        self._db.commit()

        if not claimed:
            return CycleResult(runner_outcome="skipped_already_running")

        try:
            areas = self._monitoring_areas.list_active_with_boundary()
            if not areas:
                self._finalize(
                    now=self._now_fn(),
                    last_status="success",
                    last_success_at=previous_last_success_at,
                    consecutive_failures=0,
                )
                return CycleResult(runner_outcome="success")

            sources = parse_firms_sources(self._settings.FIRMS_SOURCES)

            outcomes: list[UnitOutcome] = []
            configuration_error = False

            for area in areas:
                if configuration_error:
                    break
                for source in sources:
                    outcome, is_config_error = await self._process_unit(area, source)
                    outcomes.append(outcome)
                    self._sync_status.heartbeat(PROVIDER_NAME, now=self._now_fn())
                    self._db.commit()
                    if is_config_error:
                        configuration_error = True
                        break

            finished_at = self._now_fn()

            if configuration_error:
                self._finalize(
                    now=finished_at,
                    last_status="failed",
                    last_success_at=previous_last_success_at,
                    consecutive_failures=previous_consecutive_failures + 1,
                )
                return CycleResult(
                    runner_outcome="configuration_error",
                    units_attempted=len(outcomes),
                    units_succeeded=sum(1 for o in outcomes if o.succeeded),
                    units_failed=sum(1 for o in outcomes if not o.succeeded),
                    outcomes=outcomes,
                )

            succeeded_count = sum(1 for o in outcomes if o.succeeded)
            failed_count = len(outcomes) - succeeded_count

            if failed_count == 0:
                db_status: Literal["success", "partial_failure", "failed"] = "success"
                runner_outcome: RunnerOutcome = "success"
            elif succeeded_count > 0:
                db_status = "partial_failure"
                runner_outcome = "partial_failure"
            else:
                db_status = "failed"
                runner_outcome = "failed"

            last_success_at = finished_at if succeeded_count > 0 else previous_last_success_at
            consecutive_failures = (
                0 if succeeded_count > 0 else previous_consecutive_failures + 1
            )

            self._finalize(
                now=finished_at,
                last_status=db_status,
                last_success_at=last_success_at,
                consecutive_failures=consecutive_failures,
            )
            return CycleResult(
                runner_outcome=runner_outcome,
                units_attempted=len(outcomes),
                units_succeeded=succeeded_count,
                units_failed=failed_count,
                outcomes=outcomes,
            )
        except Exception:
            self._db.rollback()
            self._finalize(
                now=self._now_fn(),
                last_status="failed",
                last_success_at=previous_last_success_at,
                consecutive_failures=previous_consecutive_failures + 1,
            )
            raise

    # ---- per-unit processing ----------------------------------------

    async def _process_unit(
        self, area: MonitoringArea, source: str
    ) -> tuple[UnitOutcome, bool]:
        """Returns (outcome, is_configuration_error). Catches every
        expected failure category per unit so the cycle can continue
        with the remaining units -- only a missing/invalid FIRMS API
        key short-circuits the whole cycle (every remaining unit would
        fail identically)."""
        try:
            bbox = derive_bounding_box(area.boundary_geojson)
        except BoundingBoxDerivationError as exc:
            return (
                UnitOutcome(area.monitoring_area_id, source, False, f"bounding box error: {exc}"),
                False,
            )

        try:
            parsed_csv = await self._firms_client.fetch_area_csv(source=source, bbox=bbox)
        except FirmsConfigurationError:
            return (
                UnitOutcome(area.monitoring_area_id, source, False, "FIRMS configuration error"),
                True,
            )
        except FirmsError as exc:
            return (
                UnitOutcome(
                    area.monitoring_area_id, source, False, f"FIRMS request error: {type(exc).__name__}"
                ),
                False,
            )

        try:
            result = self._hotspot_import.import_detections(
                parsed_csv=parsed_csv,
                provider=PROVIDER_NAME,
                source_dataset=source,
                monitoring_area_id=area.monitoring_area_id,
                requested_bbox=bbox,
                trigger_type="scheduled",
            )
        except HotspotImportError as exc:
            return (
                UnitOutcome(
                    area.monitoring_area_id, source, False, f"import error: {type(exc).__name__}"
                ),
                False,
            )

        succeeded = result.status != "failed"
        summary = (
            f"{result.status}: fetched={result.fetched} inserted={result.inserted} "
            f"updated={result.updated} duplicate={result.duplicate}"
        )
        return UnitOutcome(area.monitoring_area_id, source, succeeded, summary), False

    # ---- finalize helper ------------------------------------------------

    def _finalize(
        self,
        *,
        now: datetime,
        last_status: Literal["success", "partial_failure", "failed"],
        last_success_at: datetime | None,
        consecutive_failures: int,
    ) -> None:
        next_scheduled_at = now + timedelta(minutes=self._settings.HOTSPOT_FETCH_INTERVAL_MINUTES)
        self._sync_status.finalize(
            PROVIDER_NAME,
            last_status=last_status,
            now=now,
            last_success_at=last_success_at,
            consecutive_failures=consecutive_failures,
            next_scheduled_at=next_scheduled_at,
        )
        self._db.commit()
