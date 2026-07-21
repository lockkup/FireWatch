from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any, Literal

from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from app.core.constants import (
    ACQUISITION_TIME_RAW_MAX_LENGTH,
    CONFIDENCE_RAW_MAX_LENGTH,
    DEDUP_FINGERPRINT_LENGTH,
    INGESTION_TRIGGER_TYPES,
    INSTRUMENT_MAX_LENGTH,
    PROVIDER_NAME_MAX_LENGTH,
    PROVIDER_VERSION_MAX_LENGTH,
    SATELLITE_HOTSPOT_DAY_NIGHT_VALUES,
    SATELLITE_MAX_LENGTH,
    SOURCE_DATASET_MAX_LENGTH,
)
from app.integrations.firms.models import BoundingBox, FirmsCsvRowError, ParsedFirmsCsv, ParsedFirmsDetection
from app.models.satellite_hotspot import SatelliteHotspot
from app.repositories.hotspot_repository import HotspotRepository
from app.services.hotspot_dedup import (
    compute_dedup_fingerprint,
    quantize_coordinate,
    quantize_measurement_2dp,
    quantize_measurement_3dp,
)
from app.services.hotspot_exceptions import (
    HotspotDedupConflictError,
    HotspotImportError,
    HotspotPersistenceError,
    HotspotValidationError,
)

# Approved mutable fields -- see "Resolved design decision 4" in the
# Phase 2.3 spec. Identity fields (provider, source_dataset, satellite,
# instrument, latitude, longitude, acquisition_date, detected_at_utc,
# dedup_fingerprint) and Phase-2.3-excluded fields (monitoring_area_id,
# is_within_monitoring_scope, ingestion_run_id) are never included here
# and are therefore never touched by an update.
_APPROVED_MUTABLE_FIELDS = (
    "provider_detection_id",
    "acquisition_time_raw",
    "confidence_raw",
    "confidence_normalized",
    "frp",
    "brightness_primary",
    "brightness_secondary",
    "scan",
    "track",
    "day_night",
    "provider_version",
    "raw_payload",
)

_MAX_ERROR_SUMMARY_ITEMS = 20
_MAX_ERROR_SUMMARY_LENGTH = 2000


def _now_naive_utc() -> datetime:
    return datetime.now(timezone.utc).replace(tzinfo=None)


def _to_naive_utc(value: datetime) -> datetime:
    """Convert a timezone-aware UTC datetime to naive UTC only at the
    persistence boundary -- the original frozen NormalizedSatelliteDetection
    is never modified."""
    return value.astimezone(timezone.utc).replace(tzinfo=None)


def _compute_acquisition_time_raw(raw_payload: dict[str, str | None]) -> str | None:
    """Resolved design decision 2: use the preserved raw CSV acq_time text,
    trimmed but never reconstructed or zero-padded."""
    value = raw_payload.get("acq_time")
    if value is None:
        return None
    trimmed = value.strip()
    return trimmed if trimmed else None


@dataclass(frozen=True)
class HotspotImportResult:
    run_id: int
    status: Literal["success", "partial_failure", "failed"]
    fetched: int
    inserted: int
    updated: int
    duplicate: int
    row_errors: list[FirmsCsvRowError] = field(default_factory=list)


class HotspotImportService:
    """Persists already-parsed, already-normalized NASA FIRMS detections.

    Connects the validated Phase 2.2 parser output (ParsedFirmsCsv) to the
    validated Phase 2.1 hotspot_ingestion_run / satellite_hotspot tables.
    Never calls FirmsClient and never makes a network request -- the
    caller is responsible for fetching and parsing before invoking this
    service. Never performs polygon containment or assigns
    monitoring_area_id on a hotspot row -- that remains a later phase's
    responsibility.
    """

    def __init__(self, db: Session, repository: HotspotRepository | None = None) -> None:
        self._db = db
        self._repository = repository or HotspotRepository(db)

    def import_detections(
        self,
        *,
        parsed_csv: ParsedFirmsCsv,
        provider: str,
        source_dataset: str,
        monitoring_area_id: int,
        requested_bbox: BoundingBox,
        trigger_type: Literal["scheduled", "manual"],
    ) -> HotspotImportResult:
        provider = provider.strip()
        source_dataset = source_dataset.strip()
        self._validate_batch(parsed_csv, provider, source_dataset, trigger_type)

        # Step 1: create and commit the audit run on its own, before any
        # hotspot processing, so it survives a later batch failure.
        run = self._repository.create_ingestion_run(
            provider=provider,
            monitoring_area_id=monitoring_area_id,
            requested_bbox=requested_bbox.model_dump(),
            trigger_type=trigger_type,
            status="running",
            started_at=_now_naive_utc(),
            records_fetched=0,
            records_inserted=0,
            records_updated=0,
            records_duplicate=0,
            records_outside_scope=0,
        )
        # Captured before commit(): the default sessionmaker configuration
        # (expire_on_commit=True) expires ORM attributes on commit, so
        # reading run.run_id afterward would trigger an implicit SELECT.
        # create_ingestion_run() already flushed the row and assigned its
        # primary key, so the value is already available here.
        run_id = run.run_id
        self._db.commit()

        fetched = len(parsed_csv.records) + len(parsed_csv.errors)
        inserted = updated = duplicate = 0

        try:
            # Step 2: process the whole batch in one outer transaction --
            # no per-hotspot commit. Parser row errors (parsed_csv.errors)
            # are not database errors and never roll back valid hotspots;
            # they were never handed to this loop in the first place.
            for record in parsed_csv.records:
                outcome = self._process_record(record, run_id=run_id)
                if outcome == "inserted":
                    inserted += 1
                elif outcome == "updated":
                    updated += 1
                else:
                    duplicate += 1

            status: Literal["success", "partial_failure"] = (
                "success" if not parsed_csv.errors else "partial_failure"
            )
            error_message = (
                None if status == "success" else self._build_error_summary(parsed_csv.errors)
            )

            # Step 3: finalize the run in the same transaction, commit once.
            self._repository.finalize_ingestion_run(
                run,
                status=status,
                finished_at=_now_naive_utc(),
                records_fetched=fetched,
                records_inserted=inserted,
                records_updated=updated,
                records_duplicate=duplicate,
                records_outside_scope=0,
                error_message=error_message,
            )
            self._db.commit()
        except HotspotImportError:
            # A validation problem discovered mid-batch -- not a database
            # failure, but the batch could not be trusted to complete.
            # Roll back any uncommitted hotspot work, then finalize the
            # already-committed audit row as failed in a fresh transaction.
            self._db.rollback()
            self._finalize_failed_run(run_id, fetched)
            raise
        except SQLAlchemyError as exc:
            # Step 4: unexpected persistence failure.
            self._db.rollback()
            self._finalize_failed_run(run_id, fetched)
            raise HotspotPersistenceError(
                "hotspot batch import failed unexpectedly during persistence"
            ) from exc

        return HotspotImportResult(
            run_id=run_id,
            status=status,
            fetched=fetched,
            inserted=inserted,
            updated=updated,
            duplicate=duplicate,
            row_errors=list(parsed_csv.errors),
        )

    # ---- per-record processing ----------------------------------------

    def _process_record(self, record: ParsedFirmsDetection, *, run_id: int) -> str:
        fingerprint = compute_dedup_fingerprint(record.detection)
        self._validate_for_persistence(record, fingerprint)

        existing = self._repository.find_hotspot_by_fingerprint(fingerprint)
        if existing is None:
            hotspot = self._build_new_hotspot(record, fingerprint, run_id=run_id)
            try:
                self._repository.add_hotspot(hotspot)
                return "inserted"
            except HotspotDedupConflictError:
                # Lost a race: another transaction inserted this exact
                # fingerprint between our select and our insert. Re-select
                # and fall through to the normal existing-row
                # classification path below -- this row is not lost, it
                # is reclassified as a duplicate or an update.
                existing = self._repository.find_hotspot_by_fingerprint(fingerprint)
                if existing is None:
                    raise HotspotPersistenceError(
                        "dedup conflict reported but no existing row was found on re-select"
                    )

        changes = self._compute_mutable_field_changes(existing, record)
        if not changes:
            return "duplicate"
        self._repository.update_mutable_fields(existing, changes)
        return "updated"

    def _build_new_hotspot(
        self, record: ParsedFirmsDetection, fingerprint: str, *, run_id: int
    ) -> SatelliteHotspot:
        detection = record.detection
        return SatelliteHotspot(
            provider=detection.provider,
            source_dataset=detection.source_dataset,
            provider_detection_id=None,
            satellite=detection.satellite,
            instrument=detection.instrument,
            latitude=quantize_coordinate(detection.latitude),
            longitude=quantize_coordinate(detection.longitude),
            acquisition_date=detection.detected_at_utc.date(),
            acquisition_time_raw=_compute_acquisition_time_raw(record.raw_payload),
            detected_at_utc=_to_naive_utc(detection.detected_at_utc),
            confidence_raw=detection.confidence_raw,
            confidence_normalized=detection.confidence_normalized,
            frp=quantize_measurement_2dp(detection.frp),
            brightness_primary=quantize_measurement_2dp(detection.brightness_ti4),
            brightness_secondary=quantize_measurement_2dp(detection.brightness_ti5),
            day_night=detection.day_night,
            scan=quantize_measurement_3dp(detection.scan),
            track=quantize_measurement_3dp(detection.track),
            provider_version=detection.provider_version,
            raw_payload=dict(record.raw_payload),
            monitoring_area_id=None,
            is_within_monitoring_scope=False,
            ingestion_run_id=run_id,
            dedup_fingerprint=fingerprint,
        )

    def _compute_mutable_field_changes(
        self, existing: SatelliteHotspot, record: ParsedFirmsDetection
    ) -> dict[str, Any]:
        detection = record.detection
        candidate_values = {
            "provider_detection_id": None,
            "acquisition_time_raw": _compute_acquisition_time_raw(record.raw_payload),
            "confidence_raw": detection.confidence_raw,
            "confidence_normalized": detection.confidence_normalized,
            "frp": quantize_measurement_2dp(detection.frp),
            "brightness_primary": quantize_measurement_2dp(detection.brightness_ti4),
            "brightness_secondary": quantize_measurement_2dp(detection.brightness_ti5),
            "scan": quantize_measurement_3dp(detection.scan),
            "track": quantize_measurement_3dp(detection.track),
            "day_night": detection.day_night,
            "provider_version": detection.provider_version,
            "raw_payload": dict(record.raw_payload),
        }
        assert set(candidate_values) == set(_APPROVED_MUTABLE_FIELDS)

        changes: dict[str, Any] = {}
        for field_name, new_value in candidate_values.items():
            if getattr(existing, field_name) != new_value:
                changes[field_name] = new_value
        return changes

    # ---- validation -----------------------------------------------------

    def _validate_batch(
        self,
        parsed_csv: ParsedFirmsCsv,
        provider: str,
        source_dataset: str,
        trigger_type: str,
    ) -> None:
        if not provider:
            raise HotspotValidationError("provider must not be blank")
        if not source_dataset:
            raise HotspotValidationError("source_dataset must not be blank")
        self._check_length("provider", provider, PROVIDER_NAME_MAX_LENGTH)
        self._check_length("source_dataset", source_dataset, SOURCE_DATASET_MAX_LENGTH)
        if trigger_type not in INGESTION_TRIGGER_TYPES:
            raise HotspotValidationError(
                f"trigger_type must be one of {INGESTION_TRIGGER_TYPES}, got {trigger_type!r}"
            )

        for record in parsed_csv.records:
            detection = record.detection
            if detection.provider != provider or detection.source_dataset != source_dataset:
                raise HotspotValidationError(
                    "parsed_csv contains a detection whose provider/source_dataset "
                    "does not match this batch's declared provider/source_dataset"
                )

    def _validate_for_persistence(self, record: ParsedFirmsDetection, fingerprint: str) -> None:
        detection = record.detection
        self._check_length("satellite", detection.satellite, SATELLITE_MAX_LENGTH)
        self._check_length("instrument", detection.instrument, INSTRUMENT_MAX_LENGTH)
        self._check_length("confidence_raw", detection.confidence_raw, CONFIDENCE_RAW_MAX_LENGTH)
        self._check_length(
            "provider_version", detection.provider_version, PROVIDER_VERSION_MAX_LENGTH
        )
        self._check_length(
            "acquisition_time_raw",
            _compute_acquisition_time_raw(record.raw_payload),
            ACQUISITION_TIME_RAW_MAX_LENGTH,
        )
        if (
            detection.day_night is not None
            and detection.day_night not in SATELLITE_HOTSPOT_DAY_NIGHT_VALUES
        ):
            raise HotspotValidationError(
                f"day_night must be one of {SATELLITE_HOTSPOT_DAY_NIGHT_VALUES} or None"
            )
        if detection.confidence_normalized is not None and not (
            0 <= detection.confidence_normalized <= 100
        ):
            raise HotspotValidationError("confidence_normalized must be between 0 and 100")
        if len(fingerprint) != DEDUP_FINGERPRINT_LENGTH:
            raise HotspotValidationError("dedup fingerprint has an unexpected length")

    @staticmethod
    def _check_length(field_name: str, value: str | None, max_length: int) -> None:
        if value is not None and len(value) > max_length:
            raise HotspotValidationError(
                f"{field_name} exceeds maximum length of {max_length} characters"
            )

    # ---- failure handling -------------------------------------------------

    def _finalize_failed_run(self, run_id: int, fetched: int) -> None:
        run = self._repository.get_ingestion_run(run_id)
        if run is None:
            # Extremely defensive: the run was committed in step 1 and
            # nothing in this service deletes ingestion runs.
            return
        self._repository.finalize_ingestion_run(
            run,
            status="failed",
            finished_at=_now_naive_utc(),
            records_fetched=fetched,
            records_inserted=0,
            records_updated=0,
            records_duplicate=0,
            records_outside_scope=0,
            error_message="hotspot batch import failed; see server logs for the underlying cause",
        )
        self._db.commit()

    def _build_error_summary(self, errors: list[FirmsCsvRowError]) -> str:
        """A bounded, deterministic-length summary of parser row errors for
        hotspot_ingestion_run.error_message. Never includes credentials, a
        FIRMS map key, a database URL, or the full CSV response -- only a
        capped sample of already-safe FirmsCsvRowError messages (Phase 2.2
        guarantees those never contain the map key)."""
        sample = errors[:_MAX_ERROR_SUMMARY_ITEMS]
        parts = [f"{len(errors)} row error(s)"]
        parts.extend(f"row {error.row_number}: {error.message}" for error in sample)
        remaining = len(errors) - len(sample)
        if remaining > 0:
            parts.append(f"(+{remaining} more)")
        summary = "; ".join(parts)
        if len(summary) > _MAX_ERROR_SUMMARY_LENGTH:
            summary = summary[: _MAX_ERROR_SUMMARY_LENGTH - 3] + "..."
        return summary
