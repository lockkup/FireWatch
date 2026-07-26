from typing import Any

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.models.hotspot_ingestion_run import HotspotIngestionRun
from app.models.satellite_hotspot import SatelliteHotspot
from app.services.hotspot_exceptions import HotspotDedupConflictError


class HotspotRepository:
    """Persistence-only access to hotspot_ingestion_run and
    satellite_hotspot.

    Manages both tables because they form one ingestion operation (every
    satellite_hotspot row belongs to exactly one hotspot_ingestion_run).
    Deliberately contains no business logic: fingerprint canonicalization,
    duplicate/update classification, status selection, counter
    calculation, parser-error policy, and transaction orchestration
    (commit/rollback) all belong to HotspotImportService, not here --
    this class only ever flushes, never commits or rolls back the outer
    transaction.
    """

    def __init__(self, db: Session) -> None:
        self._db = db

    def create_ingestion_run(self, **fields: Any) -> HotspotIngestionRun:
        run = HotspotIngestionRun(**fields)
        self._db.add(run)
        self._db.flush()
        return run

    def find_hotspot_by_fingerprint(self, dedup_fingerprint: str) -> SatelliteHotspot | None:
        return self._db.scalar(
            select(SatelliteHotspot).where(
                SatelliteHotspot.dedup_fingerprint == dedup_fingerprint
            )
        )

    def get_by_id(self, hotspot_id: int) -> SatelliteHotspot | None:
        """Existing-record lookup by primary key (Phase 3B2 --
        HotspotRiskEvaluationService resolves a batch of hotspot_ids to
        their SatelliteHotspot rows before evaluating each one)."""
        return self._db.scalar(
            select(SatelliteHotspot).where(SatelliteHotspot.hotspot_id == hotspot_id)
        )

    def add_hotspot(self, hotspot: SatelliteHotspot) -> SatelliteHotspot:
        """Insert a new hotspot row.

        Wrapped in a nested transaction (SAVEPOINT) so that a concurrent
        insert of the same dedup_fingerprint -- a race between this
        transaction's earlier find_hotspot_by_fingerprint() select and
        this insert -- only rolls back this one row, not the whole batch.
        satellite_hotspot has exactly one UNIQUE constraint
        (dedup_fingerprint, see uq_satellite_hotspot_dedup_fingerprint),
        so re-selecting by fingerprint after an IntegrityError is a
        reliable way to identify that race without parsing
        driver-specific constraint-name text out of the raw exception.
        """
        try:
            with self._db.begin_nested():
                self._db.add(hotspot)
                self._db.flush()
        except IntegrityError as exc:
            existing = self.find_hotspot_by_fingerprint(hotspot.dedup_fingerprint)
            if existing is not None:
                raise HotspotDedupConflictError(hotspot.dedup_fingerprint) from exc
            # Not the dedup race -- some other, unrelated integrity
            # failure. Let it propagate so the outer batch transaction
            # fails and rolls back, per the caller's transaction policy.
            raise
        return hotspot

    def update_mutable_fields(
        self, hotspot: SatelliteHotspot, changes: dict[str, Any]
    ) -> None:
        """Apply an already-decided set of field changes to an existing
        row. Never decides *what* changed -- the caller (the service) has
        already computed `changes` from its own mutable-field diff."""
        for field_name, value in changes.items():
            setattr(hotspot, field_name, value)
        self._db.flush()

    def finalize_ingestion_run(self, run: HotspotIngestionRun, **fields: Any) -> None:
        for field_name, value in fields.items():
            setattr(run, field_name, value)
        self._db.flush()

    def get_ingestion_run(self, run_id: int) -> HotspotIngestionRun | None:
        return self._db.scalar(
            select(HotspotIngestionRun).where(HotspotIngestionRun.run_id == run_id)
        )
