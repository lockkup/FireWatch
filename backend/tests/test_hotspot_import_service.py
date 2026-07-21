from datetime import date, datetime, timezone
from decimal import Decimal

import pytest
from sqlalchemy.exc import IntegrityError, OperationalError

from app.integrations.firms.models import (
    BoundingBox,
    FirmsCsvRowError,
    NormalizedSatelliteDetection,
    ParsedFirmsCsv,
    ParsedFirmsDetection,
)
from app.models.hotspot_ingestion_run import HotspotIngestionRun
from app.models.satellite_hotspot import SatelliteHotspot
from app.repositories.hotspot_repository import HotspotRepository
from app.services.hotspot_exceptions import HotspotPersistenceError, HotspotValidationError
from app.services.hotspot_import_service import HotspotImportService

# ---- Service tests only. FakeSession is a lightweight, purpose-built
# in-memory stand-in for sqlalchemy.orm.Session -- no real engine, no real
# database connection, no SQLite, no MySQL, no Docker. Never calls
# FirmsClient or makes a network request anywhere in this file.


class _NoOpNestedTransaction:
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
        self._committed_hotspots: dict[int, SatelliteHotspot] = {}
        self._committed_runs: dict[int, HotspotIngestionRun] = {}
        self._next_hotspot_id = 1
        self._next_run_id = 1

        # Test-controlled failure injection.
        self.force_error_on_next_hotspot_flush: Exception | None = None
        self._phantom_conflicts: dict[str, SatelliteHotspot] = {}
        self._phantom_visible: set[str] = set()

    def register_phantom_conflict(self, fingerprint: str, hotspot: SatelliteHotspot) -> None:
        """Simulates a row committed by a concurrent transaction: invisible
        to scalar() until this session's own insert collides with it."""
        self._phantom_conflicts[fingerprint] = hotspot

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
                if obj.dedup_fingerprint in self._phantom_conflicts:
                    self._phantom_visible.add(obj.dedup_fingerprint)
                    self._pending.remove(obj)
                    raise IntegrityError(
                        "INSERT INTO satellite_hotspot ...",
                        {},
                        Exception(
                            "Duplicate entry for key "
                            "'uq_satellite_hotspot_dedup_fingerprint'"
                        ),
                    )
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
        if entity is SatelliteHotspot:
            for h in self._hotspots.values():
                if getattr(h, column_key) == value:
                    return h
            if column_key == "dedup_fingerprint" and value in self._phantom_visible:
                return self._phantom_conflicts[value]
            return None
        for r in self._runs.values():
            if getattr(r, column_key) == value:
                return r
        return None

    def begin_nested(self) -> _NoOpNestedTransaction:
        return _NoOpNestedTransaction()

    def commit(self) -> None:
        self.commit_count += 1
        self._committed_hotspots = dict(self._hotspots)
        self._committed_runs = dict(self._runs)

    def rollback(self) -> None:
        self.rollback_count += 1
        self._pending.clear()
        self._hotspots = dict(self._committed_hotspots)
        self._runs = dict(self._committed_runs)


_BBOX = BoundingBox(west=100.0, south=18.0, east=101.0, north=19.0)


def _detection(**overrides) -> NormalizedSatelliteDetection:
    defaults = dict(
        provider="NASA_FIRMS",
        source_dataset="VIIRS_NOAA20_NRT",
        latitude=Decimal("19.539000"),
        longitude=Decimal("101.101000"),
        detected_at_utc=datetime(2026, 1, 5, 0, 5, 30, tzinfo=timezone.utc),
        satellite="N20",
        instrument="VIIRS",
        confidence_raw="n",
        confidence_normalized=None,
        brightness_ti4=Decimal("335.20"),
        brightness_ti5=Decimal("295.10"),
        frp=Decimal("12.40"),
        scan=Decimal("0.390"),
        track=Decimal("0.360"),
        day_night="D",
        provider_version="2.0NRT",
    )
    defaults.update(overrides)
    return NormalizedSatelliteDetection(**defaults)


def _record(raw_payload_overrides: dict | None = None, **detection_overrides) -> ParsedFirmsDetection:
    detection = _detection(**detection_overrides)
    raw_payload = {
        "latitude": str(detection.latitude),
        "longitude": str(detection.longitude),
        "bright_ti4": str(detection.brightness_ti4) if detection.brightness_ti4 is not None else "",
        "scan": str(detection.scan) if detection.scan is not None else "",
        "track": str(detection.track) if detection.track is not None else "",
        "acq_date": detection.detected_at_utc.date().isoformat(),
        "acq_time": "530",
        "satellite": detection.satellite or "",
        "instrument": detection.instrument or "",
        "confidence": detection.confidence_raw or "",
        "version": detection.provider_version or "",
        "bright_ti5": str(detection.brightness_ti5) if detection.brightness_ti5 is not None else "",
        "frp": str(detection.frp) if detection.frp is not None else "",
        "daynight": detection.day_night or "",
    }
    if raw_payload_overrides:
        raw_payload.update(raw_payload_overrides)
    return ParsedFirmsDetection(detection=detection, raw_payload=raw_payload)


def _service() -> tuple[HotspotImportService, FakeSession]:
    session = FakeSession()
    repository = HotspotRepository(session)
    return HotspotImportService(session, repository), session


def _import(service, *, records=(), errors=(), **overrides):
    parsed_csv = ParsedFirmsCsv(records=list(records), errors=list(errors))
    kwargs = dict(
        parsed_csv=parsed_csv,
        provider="NASA_FIRMS",
        source_dataset="VIIRS_NOAA20_NRT",
        monitoring_area_id=1,
        requested_bbox=_BBOX,
        trigger_type="manual",
    )
    kwargs.update(overrides)
    return service.import_detections(**kwargs)


# ---- insert / duplicate / update classification -----------------------


def test_fresh_insert_creates_new_hotspot_and_increments_inserted():
    service, session = _service()

    result = _import(service, records=[_record()])

    assert result.status == "success"
    assert result.inserted == 1
    assert result.updated == 0
    assert result.duplicate == 0
    assert len(session._hotspots) == 1


def test_exact_duplicate_does_not_modify_existing_row():
    service, session = _service()
    _import(service, records=[_record()])

    result = _import(service, records=[_record()])

    assert result.inserted == 0
    assert result.updated == 0
    assert result.duplicate == 1
    assert len(session._hotspots) == 1


def test_mutable_field_change_updates_existing_row():
    service, session = _service()
    _import(service, records=[_record()])

    result = _import(service, records=[_record(confidence_raw="h")])

    assert result.inserted == 0
    assert result.updated == 1
    assert result.duplicate == 0
    (hotspot,) = session._hotspots.values()
    assert hotspot.confidence_raw == "h"


def test_differences_beyond_db_precision_do_not_cause_update():
    # raw_payload is itself an approved mutable field compared structurally
    # (see "Compare raw_payload structurally" in the spec), so it is held
    # fixed here -- only the typed, quantized frp value varies -- to
    # isolate this test to the numeric-precision comparison alone.
    service, session = _service()
    _import(
        service,
        records=[_record(frp=Decimal("12.401"), raw_payload_overrides={"frp": "12.40"})],
    )  # -> quantizes to 12.40

    result = _import(
        service,
        records=[_record(frp=Decimal("12.4009"), raw_payload_overrides={"frp": "12.40"})],
    )  # -> also quantizes to 12.40

    assert result.updated == 0
    assert result.duplicate == 1


def test_immutable_identity_fields_are_never_changed_by_an_update():
    service, session = _service()
    _import(service, records=[_record()])
    (original,) = session._hotspots.values()
    original_identity = (
        original.provider,
        original.source_dataset,
        original.satellite,
        original.instrument,
        original.latitude,
        original.longitude,
        original.acquisition_date,
        original.detected_at_utc,
        original.dedup_fingerprint,
    )

    _import(service, records=[_record(confidence_raw="h", frp=Decimal("99.99"))])

    (updated,) = session._hotspots.values()
    updated_identity = (
        updated.provider,
        updated.source_dataset,
        updated.satellite,
        updated.instrument,
        updated.latitude,
        updated.longitude,
        updated.acquisition_date,
        updated.detected_at_utc,
        updated.dedup_fingerprint,
    )
    assert updated_identity == original_identity


def test_existing_ingestion_run_id_is_preserved_on_update():
    service, session = _service()
    first_result = _import(service, records=[_record()])
    (hotspot,) = session._hotspots.values()
    assert hotspot.ingestion_run_id == first_result.run_id

    second_result = _import(service, records=[_record(confidence_raw="h")])

    assert second_result.run_id != first_result.run_id
    (hotspot_after_update,) = session._hotspots.values()
    assert hotspot_after_update.ingestion_run_id == first_result.run_id


# ---- field mapping ------------------------------------------------------


def test_brightness_ti4_and_ti5_map_to_primary_and_secondary():
    service, session = _service()
    record = _record(brightness_ti4=Decimal("330.11"), brightness_ti5=Decimal("290.22"))

    _import(service, records=[record])

    (hotspot,) = session._hotspots.values()
    assert hotspot.brightness_primary == Decimal("330.11")
    assert hotspot.brightness_secondary == Decimal("290.22")


def test_acquisition_time_raw_preserves_trimmed_original_text_without_padding():
    service, session = _service()
    record = _record(raw_payload_overrides={"acq_time": "  5  "})

    _import(service, records=[record])

    (hotspot,) = session._hotspots.values()
    assert hotspot.acquisition_time_raw == "5"


def test_aware_utc_detection_timestamp_is_persisted_as_naive_utc():
    service, session = _service()
    record = _record(detected_at_utc=datetime(2026, 1, 5, 0, 5, 30, tzinfo=timezone.utc))

    _import(service, records=[record])

    (hotspot,) = session._hotspots.values()
    assert hotspot.detected_at_utc == datetime(2026, 1, 5, 0, 5, 30)
    assert hotspot.detected_at_utc.tzinfo is None
    assert hotspot.acquisition_date == date(2026, 1, 5)


# ---- parser row errors ---------------------------------------------------


def test_valid_rows_persist_when_parser_row_errors_exist():
    service, session = _service()
    errors = [FirmsCsvRowError(row_number=3, message="invalid day_night")]

    result = _import(service, records=[_record()], errors=errors)

    assert result.inserted == 1
    assert len(session._hotspots) == 1
    assert result.status == "partial_failure"


def test_partial_failure_status_and_counters():
    service, session = _service()
    errors = [
        FirmsCsvRowError(row_number=3, message="invalid day_night"),
        FirmsCsvRowError(row_number=5, message="invalid acq_time"),
    ]

    result = _import(service, records=[_record()], errors=errors)

    assert result.status == "partial_failure"
    assert result.fetched == 3
    assert result.inserted == 1


def test_parser_errors_are_returned_unchanged():
    service, session = _service()
    errors = [
        FirmsCsvRowError(row_number=3, message="invalid day_night"),
        FirmsCsvRowError(row_number=5, message="invalid acq_time"),
    ]

    result = _import(service, records=[_record()], errors=errors)

    assert result.row_errors == errors


def test_empty_valid_batch_with_only_errors_still_succeeds_as_partial_failure():
    service, session = _service()
    errors = [FirmsCsvRowError(row_number=2, message="invalid latitude")]

    result = _import(service, records=[], errors=errors)

    assert result.inserted == 0
    assert result.updated == 0
    assert result.duplicate == 0
    assert result.status == "partial_failure"
    assert result.fetched == 1
    assert len(session._hotspots) == 0


def test_empty_valid_batch_with_no_errors_succeeds():
    service, session = _service()

    result = _import(service, records=[], errors=[])

    assert result.status == "success"
    assert result.fetched == 0
    assert result.inserted == 0


# ---- batch validation -----------------------------------------------------


def test_mixed_provider_batch_is_rejected():
    service, session = _service()
    bad_record = _record(provider="OTHER_PROVIDER")

    with pytest.raises(HotspotValidationError):
        _import(service, records=[_record(), bad_record])

    assert len(session._hotspots) == 0
    assert len(session._runs) == 0


def test_mixed_source_dataset_batch_is_rejected():
    service, session = _service()
    bad_record = _record(source_dataset="VIIRS_NOAA21_NRT")

    with pytest.raises(HotspotValidationError):
        _import(service, records=[_record(), bad_record])

    assert len(session._hotspots) == 0
    assert len(session._runs) == 0


def test_oversized_provider_version_fails_with_safe_validation_error():
    service, session = _service()
    record = _record(provider_version="X" * 21)  # PROVIDER_VERSION_MAX_LENGTH is 20

    with pytest.raises(HotspotValidationError) as excinfo:
        _import(service, records=[record])

    assert "provider_version" in str(excinfo.value)
    # The audit run was still created and must be finalized as failed, not
    # left stuck at "running".
    (run,) = session._runs.values()
    assert run.status == "failed"
    assert run.records_inserted == 0


# ---- unexpected persistence failure / rollback ----------------------------


def test_full_rollback_on_unexpected_database_failure():
    service, session = _service()
    _import(service, records=[_record(source_dataset="VIIRS_NOAA20_NRT", satellite="N20")])
    assert len(session._hotspots) == 1  # baseline from a prior successful import

    session.force_error_on_next_hotspot_flush = OperationalError(
        "INSERT INTO satellite_hotspot ...", {}, Exception("simulated connection lost")
    )
    second_record = _record(satellite="N21")  # a distinct, new fingerprint

    with pytest.raises(HotspotPersistenceError):
        _import(service, records=[second_record])

    # Only the baseline row from the earlier successful import remains --
    # nothing from the failed batch was committed.
    assert len(session._hotspots) == 1
    assert session._hotspots[1].satellite == "N20"


def test_failed_ingestion_run_audit_update_after_rollback():
    service, session = _service()
    session.force_error_on_next_hotspot_flush = OperationalError(
        "INSERT INTO satellite_hotspot ...", {}, Exception("simulated connection lost")
    )

    with pytest.raises(HotspotPersistenceError):
        _import(service, records=[_record()])

    (run,) = session._runs.values()
    assert run.status == "failed"
    assert run.records_inserted == 0
    assert run.records_updated == 0
    assert run.records_duplicate == 0
    assert run.finished_at is not None


def test_unexpected_failure_exception_never_contains_raw_driver_text():
    service, session = _service()
    secret_bearing_message = (
        "connection to server at mysql://firewatch_app:S3cretPW@127.0.0.1:3306 failed"
    )
    session.force_error_on_next_hotspot_flush = OperationalError(
        "INSERT INTO satellite_hotspot ...", {}, Exception(secret_bearing_message)
    )

    with pytest.raises(HotspotPersistenceError) as excinfo:
        _import(service, records=[_record()])

    assert "S3cretPW" not in str(excinfo.value)
    assert "mysql://" not in str(excinfo.value)
    # The real cause is preserved for internal diagnostics only, never in
    # the message a caller would see via str(exc).
    assert excinfo.value.__cause__ is not None


def test_unrelated_integrity_error_is_not_swallowed():
    service, session = _service()
    session.force_error_on_next_hotspot_flush = IntegrityError(
        "INSERT INTO satellite_hotspot ...",
        {},
        Exception("Cannot add or update a child row: a foreign key constraint fails"),
    )

    with pytest.raises(HotspotPersistenceError):
        _import(service, records=[_record()])

    assert len(session._hotspots) == 0


# ---- concurrent dedup-fingerprint race -------------------------------------


def _build_phantom(record: ParsedFirmsDetection, *, ingestion_run_id: int, **overrides) -> SatelliteHotspot:
    """A row as if committed by a concurrent transaction -- invisible to
    this session's first select but colliding when this session's own
    insert flushes. Defaults to matching `record` exactly on every
    approved mutable field (a true duplicate); pass overrides to diverge
    on one or more of them (simulating a provider correction)."""
    defaults = dict(
        provider=record.detection.provider,
        source_dataset=record.detection.source_dataset,
        provider_detection_id=None,
        satellite=record.detection.satellite,
        instrument=record.detection.instrument,
        latitude=record.detection.latitude,
        longitude=record.detection.longitude,
        acquisition_date=record.detection.detected_at_utc.date(),
        acquisition_time_raw="530",
        detected_at_utc=record.detection.detected_at_utc.replace(tzinfo=None),
        confidence_raw=record.detection.confidence_raw,
        confidence_normalized=record.detection.confidence_normalized,
        frp=record.detection.frp,
        brightness_primary=record.detection.brightness_ti4,
        brightness_secondary=record.detection.brightness_ti5,
        day_night=record.detection.day_night,
        scan=record.detection.scan,
        track=record.detection.track,
        provider_version=record.detection.provider_version,
        raw_payload=dict(record.raw_payload),
        monitoring_area_id=None,
        is_within_monitoring_scope=False,
        ingestion_run_id=ingestion_run_id,
        dedup_fingerprint="",  # filled in by the caller once computed
    )
    defaults.update(overrides)
    return SatelliteHotspot(**defaults)


def test_duplicate_unique_race_is_recovered_as_duplicate():
    from app.services.hotspot_dedup import compute_dedup_fingerprint

    service, session = _service()
    record = _record()
    fingerprint = compute_dedup_fingerprint(record.detection)

    # Phantom matches `record` on every approved mutable field -- a true
    # duplicate, not a correction.
    phantom = _build_phantom(record, ingestion_run_id=999)
    phantom.dedup_fingerprint = fingerprint
    phantom.hotspot_id = 42
    session.register_phantom_conflict(fingerprint, phantom)

    result = _import(service, records=[record])

    # The row is not lost: it is recognized as the (now-visible) existing
    # row and classified as a duplicate (no mutable-field differences).
    assert result.inserted == 0
    assert result.duplicate == 1
    assert result.updated == 0


def test_duplicate_unique_race_is_recovered_as_update():
    from app.services.hotspot_dedup import compute_dedup_fingerprint

    service, session = _service()
    record = _record()
    fingerprint = compute_dedup_fingerprint(record.detection)

    # Phantom diverges from `record` on an approved mutable field
    # (confidence_raw) -- simulates a provider correction arriving as a
    # concurrent insert that raced this session's own insert.
    phantom = _build_phantom(record, ingestion_run_id=999, confidence_raw="l")
    phantom.dedup_fingerprint = fingerprint
    phantom.hotspot_id = 42
    session.register_phantom_conflict(fingerprint, phantom)
    original_identity = (
        phantom.provider,
        phantom.source_dataset,
        phantom.satellite,
        phantom.instrument,
        phantom.latitude,
        phantom.longitude,
        phantom.acquisition_date,
        phantom.detected_at_utc,
        phantom.dedup_fingerprint,
    )

    result = _import(service, records=[record])

    assert result.inserted == 0
    assert result.duplicate == 0
    assert result.updated == 1
    # The race-recovered row's mutable field was actually updated to the
    # new record's value (record.detection.confidence_raw == "n").
    assert phantom.confidence_raw == "n"
    # Immutable identity fields are untouched by the update.
    updated_identity = (
        phantom.provider,
        phantom.source_dataset,
        phantom.satellite,
        phantom.instrument,
        phantom.latitude,
        phantom.longitude,
        phantom.acquisition_date,
        phantom.detected_at_utc,
        phantom.dedup_fingerprint,
    )
    assert updated_identity == original_identity
    # The original ingestion_run_id (from the "concurrent" insert) is
    # preserved -- not overwritten with this batch's own run id.
    assert phantom.ingestion_run_id == 999
    assert phantom.ingestion_run_id != result.run_id


# ---- source hygiene ---------------------------------------------------------


def test_service_never_imports_firms_client():
    from pathlib import Path

    source = Path(__file__).resolve().parent.parent.joinpath(
        "app", "services", "hotspot_import_service.py"
    ).read_text(encoding="utf-8")

    # Checks actual usage, not the bare substring -- this module's own
    # docstring legitimately mentions "FirmsClient" in prose to document
    # that it is never called.
    assert "import FirmsClient" not in source
    assert "FirmsClient(" not in source
    assert "import httpx" not in source
    assert "fetch_area_csv(" not in source
