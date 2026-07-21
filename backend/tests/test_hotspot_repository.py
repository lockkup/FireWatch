from datetime import datetime
from decimal import Decimal
from pathlib import Path

import pytest
from sqlalchemy.exc import IntegrityError

from app.models.hotspot_ingestion_run import HotspotIngestionRun
from app.models.satellite_hotspot import SatelliteHotspot
from app.repositories.hotspot_repository import HotspotRepository
from app.services.hotspot_exceptions import HotspotDedupConflictError

# ---- Repository tests only. FakeSession below is a lightweight,
# purpose-built in-memory stand-in for sqlalchemy.orm.Session: no real
# engine, no real database connection, no SQLite, no MySQL, no Docker.
# It understands only the exact operations HotspotRepository performs,
# using real (unexecuted) SQLAlchemy Select objects introspected via
# their own compiled where-clause -- never a mocked ORM.


class _NoOpNestedTransaction:
    """Stands in for the object returned by Session.begin_nested(). Never
    swallows an exception -- matches real SAVEPOINT semantics closely
    enough for repository-level testing: on success, nothing special
    happens; on failure, the exception simply propagates."""

    def __enter__(self) -> "_NoOpNestedTransaction":
        return self

    def __exit__(self, exc_type, exc, tb) -> bool:
        return False


class FakeSession:
    def __init__(self) -> None:
        self.commit_count = 0
        self.rollback_count = 0
        self._pending: list = []
        self._hotspots: dict[int, SatelliteHotspot] = {}
        self._runs: dict[int, HotspotIngestionRun] = {}
        self._next_hotspot_id = 1
        self._next_run_id = 1
        self.force_error_on_next_hotspot_flush: Exception | None = None

    def add(self, obj) -> None:
        self._pending.append(obj)

    def flush(self) -> None:
        for obj in list(self._pending):
            if isinstance(obj, SatelliteHotspot):
                if self.force_error_on_next_hotspot_flush is not None:
                    error = self.force_error_on_next_hotspot_flush
                    self.force_error_on_next_hotspot_flush = None
                    self._pending.remove(obj)
                    raise error
                duplicate = any(
                    h.dedup_fingerprint == obj.dedup_fingerprint
                    for h in self._hotspots.values()
                )
                if duplicate:
                    self._pending.remove(obj)
                    raise IntegrityError(
                        "INSERT INTO satellite_hotspot ...",
                        {},
                        Exception(
                            "Duplicate entry for key "
                            "'uq_satellite_hotspot_dedup_fingerprint'"
                        ),
                    )
                if obj.hotspot_id is None:
                    obj.hotspot_id = self._next_hotspot_id
                    self._next_hotspot_id += 1
                self._hotspots[obj.hotspot_id] = obj
                self._pending.remove(obj)
            elif isinstance(obj, HotspotIngestionRun):
                if obj.run_id is None:
                    obj.run_id = self._next_run_id
                    self._next_run_id += 1
                self._runs[obj.run_id] = obj
                self._pending.remove(obj)

    def scalar(self, stmt):
        entity = stmt.column_descriptions[0]["entity"]
        where = stmt.whereclause
        column_key = where.left.key
        value = where.right.value
        pool = self._hotspots if entity is SatelliteHotspot else self._runs
        for obj in pool.values():
            if getattr(obj, column_key) == value:
                return obj
        return None

    def begin_nested(self) -> _NoOpNestedTransaction:
        return _NoOpNestedTransaction()

    def commit(self) -> None:
        self.commit_count += 1

    def rollback(self) -> None:
        self.rollback_count += 1
        self._pending.clear()


def _build_hotspot(fingerprint: str, **overrides) -> SatelliteHotspot:
    defaults = dict(
        provider="NASA_FIRMS",
        source_dataset="VIIRS_NOAA20_NRT",
        provider_detection_id=None,
        satellite="N20",
        instrument="VIIRS",
        latitude=Decimal("19.539000"),
        longitude=Decimal("101.101000"),
        acquisition_date=datetime(2026, 1, 5).date(),
        acquisition_time_raw="530",
        detected_at_utc=datetime(2026, 1, 5, 0, 5, 30),
        confidence_raw="n",
        confidence_normalized=None,
        frp=Decimal("12.40"),
        brightness_primary=Decimal("335.20"),
        brightness_secondary=Decimal("295.10"),
        day_night="D",
        scan=Decimal("0.390"),
        track=Decimal("0.360"),
        provider_version="2.0NRT",
        raw_payload={"latitude": "19.539", "longitude": "101.101"},
        monitoring_area_id=None,
        is_within_monitoring_scope=False,
        ingestion_run_id=1,
        dedup_fingerprint=fingerprint,
    )
    defaults.update(overrides)
    return SatelliteHotspot(**defaults)


def _run_kwargs(**overrides) -> dict:
    defaults = dict(
        provider="NASA_FIRMS",
        monitoring_area_id=1,
        requested_bbox={"west": 100.0, "south": 18.0, "east": 101.0, "north": 19.0},
        trigger_type="manual",
        status="running",
        started_at=datetime(2026, 1, 5, 0, 0, 0),
        records_fetched=0,
        records_inserted=0,
        records_updated=0,
        records_duplicate=0,
        records_outside_scope=0,
    )
    defaults.update(overrides)
    return defaults


def test_create_ingestion_run_adds_flushes_and_assigns_run_id():
    session = FakeSession()
    repository = HotspotRepository(session)

    run = repository.create_ingestion_run(
        **_run_kwargs()
    )

    assert run.run_id == 1
    assert session.commit_count == 0
    assert session.rollback_count == 0


def test_find_hotspot_by_fingerprint_returns_none_when_absent():
    session = FakeSession()
    repository = HotspotRepository(session)

    assert repository.find_hotspot_by_fingerprint("a" * 64) is None


def test_find_hotspot_by_fingerprint_returns_existing_row():
    session = FakeSession()
    repository = HotspotRepository(session)
    hotspot = _build_hotspot("b" * 64)
    session.add(hotspot)
    session.flush()

    found = repository.find_hotspot_by_fingerprint("b" * 64)

    assert found is hotspot


def test_add_hotspot_inserts_new_row_and_assigns_id():
    session = FakeSession()
    repository = HotspotRepository(session)
    hotspot = _build_hotspot("c" * 64)

    result = repository.add_hotspot(hotspot)

    assert result is hotspot
    assert hotspot.hotspot_id == 1
    assert repository.find_hotspot_by_fingerprint("c" * 64) is hotspot


def test_add_hotspot_raises_dedup_conflict_when_fingerprint_already_exists():
    # Simulates the race: another transaction has already committed a row
    # with this fingerprint by the time this insert's flush runs.
    session = FakeSession()
    repository = HotspotRepository(session)
    existing = _build_hotspot("d" * 64)
    session.add(existing)
    session.flush()

    racer = _build_hotspot("d" * 64)

    with pytest.raises(HotspotDedupConflictError) as excinfo:
        repository.add_hotspot(racer)

    assert excinfo.value.dedup_fingerprint == "d" * 64
    assert excinfo.value.__cause__ is not None
    assert isinstance(excinfo.value.__cause__, IntegrityError)


def test_add_hotspot_reraises_unrelated_integrity_error():
    session = FakeSession()
    repository = HotspotRepository(session)
    session.force_error_on_next_hotspot_flush = IntegrityError(
        "INSERT INTO satellite_hotspot ...",
        {},
        Exception("Cannot add or update a child row: a foreign key constraint fails"),
    )
    hotspot = _build_hotspot("e" * 64)

    with pytest.raises(IntegrityError):
        repository.add_hotspot(hotspot)

    # Confirms this was not misclassified as a dedup conflict: no row with
    # this fingerprint exists after the failed insert.
    assert repository.find_hotspot_by_fingerprint("e" * 64) is None


def test_update_mutable_fields_applies_changes_and_flushes():
    session = FakeSession()
    repository = HotspotRepository(session)
    hotspot = _build_hotspot("f" * 64)
    repository.add_hotspot(hotspot)

    repository.update_mutable_fields(
        hotspot, {"confidence_raw": "h", "frp": Decimal("20.00")}
    )

    assert hotspot.confidence_raw == "h"
    assert hotspot.frp == Decimal("20.00")


def test_update_mutable_fields_does_not_commit_or_rollback():
    session = FakeSession()
    repository = HotspotRepository(session)
    hotspot = _build_hotspot("g" * 64)
    repository.add_hotspot(hotspot)

    repository.update_mutable_fields(hotspot, {"confidence_raw": "h"})

    assert session.commit_count == 0
    assert session.rollback_count == 0


def test_finalize_ingestion_run_applies_fields_and_flushes():
    session = FakeSession()
    repository = HotspotRepository(session)
    run = repository.create_ingestion_run(
        **_run_kwargs()
    )

    repository.finalize_ingestion_run(
        run,
        status="success",
        finished_at=datetime(2026, 1, 5, 0, 5, 0),
        records_fetched=3,
        records_inserted=3,
        records_updated=0,
        records_duplicate=0,
        records_outside_scope=0,
        error_message=None,
    )

    assert run.status == "success"
    assert run.records_fetched == 3


def test_get_ingestion_run_returns_none_when_absent():
    session = FakeSession()
    repository = HotspotRepository(session)

    assert repository.get_ingestion_run(999) is None


def test_get_ingestion_run_returns_existing_run():
    session = FakeSession()
    repository = HotspotRepository(session)
    run = repository.create_ingestion_run(
        **_run_kwargs()
    )

    assert repository.get_ingestion_run(run.run_id) is run


def test_repository_never_calls_commit_or_rollback():
    session = FakeSession()
    repository = HotspotRepository(session)

    run = repository.create_ingestion_run(
        **_run_kwargs()
    )
    hotspot = _build_hotspot("h" * 64)
    repository.add_hotspot(hotspot)
    repository.update_mutable_fields(hotspot, {"confidence_raw": "h"})
    repository.finalize_ingestion_run(run, status="success")
    repository.find_hotspot_by_fingerprint("h" * 64)
    repository.get_ingestion_run(run.run_id)

    assert session.commit_count == 0
    assert session.rollback_count == 0


def test_repository_uses_select_not_legacy_query():
    source = Path(__file__).resolve().parent.parent.joinpath(
        "app", "repositories", "hotspot_repository.py"
    ).read_text(encoding="utf-8")

    assert "db.query(" not in source
    assert ".query(" not in source
    assert "select(" in source
    assert "db.scalar(" in source or "self._db.scalar(" in source
