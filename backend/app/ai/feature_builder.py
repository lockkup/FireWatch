"""Pure transformation from committed lineage facts to one training-dataset
record (Phase 5.1 -- Verified AI Dataset Export Foundation).

Accepts only already-eligible, already lineage-validated row facts
(TrainingDatasetSourceRow) -- see
app/repositories/training_dataset_repository.py for the one bounded
read-only query that produces those facts and
app/services/training_dataset_export_service.py for the lineage
validation and CSV writer that consume this module's output. Contains no
database access, no file writing, no model training, and no risk
calculation of any kind.

Every column here is exactly one of the fields authorized by Phase 5.1
section E -- no risk score, risk level, alert lifecycle field, note, or
user-identifying field is ever read or produced here (Phase 5.1 section
F).
"""

from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal

from app.schemas.fire_alert_verification import training_label as _training_label

DATASET_SCHEMA_VERSION = "firewatch_verified_hotspot_v1"

CSV_COLUMNS: tuple[str, ...] = (
    "dataset_schema_version",
    "verification_id",
    "alert_id",
    "risk_evaluation_id",
    "hotspot_id",
    "training_label",
    "provider",
    "source_dataset",
    "satellite",
    "instrument",
    "latitude",
    "longitude",
    "detected_at_utc",
    "detected_hour_utc",
    "detected_month",
    "confidence_normalized",
    "frp",
    "brightness_primary",
    "brightness_secondary",
    "day_night",
    "scan",
    "track",
    "monitoring_area_id",
    "zone_id",
    "has_valid_burn_permission",
    "has_confirmed_normal_source",
)


@dataclass(frozen=True)
class TrainingDatasetSourceRow:
    """Exactly the committed lineage facts training_dataset_repository.py
    reads for one eligible verification. alert_hotspot_id/
    evaluation_hotspot_id/evaluation_status exist only so
    training_dataset_export_service.py can validate exact lineage (Phase
    5.1 section G) -- they are never copied into TrainingDatasetRecord
    below."""

    verification_id: int
    alert_id: int
    review_status: str
    outcome: str
    risk_evaluation_id: int
    alert_hotspot_id: int
    evaluation_hotspot_id: int
    evaluation_status: str
    monitoring_area_id: int | None
    zone_id: int | None
    valid_permission_ids: list
    confirmed_normal_source_ids: list
    provider: str
    source_dataset: str
    satellite: str | None
    instrument: str | None
    latitude: Decimal
    longitude: Decimal
    detected_at_utc: datetime
    confidence_normalized: int | None
    frp: Decimal | None
    brightness_primary: Decimal | None
    brightness_secondary: Decimal | None
    day_night: str | None
    scan: Decimal | None
    track: Decimal | None


@dataclass(frozen=True)
class TrainingDatasetRecord:
    """One exported dataset row -- exactly the columns authorized by
    Phase 5.1 section E, in CSV_COLUMNS order."""

    dataset_schema_version: str
    verification_id: int
    alert_id: int
    risk_evaluation_id: int
    hotspot_id: int
    training_label: str
    provider: str
    source_dataset: str
    satellite: str | None
    instrument: str | None
    latitude: Decimal
    longitude: Decimal
    detected_at_utc: datetime
    detected_hour_utc: int
    detected_month: int
    confidence_normalized: int | None
    frp: Decimal | None
    brightness_primary: Decimal | None
    brightness_secondary: Decimal | None
    day_night: str | None
    scan: Decimal | None
    track: Decimal | None
    monitoring_area_id: int
    zone_id: int
    has_valid_burn_permission: bool
    has_confirmed_normal_source: bool


def build_dataset_record(row: TrainingDatasetSourceRow) -> TrainingDatasetRecord:
    """Builds one typed dataset record from one already-eligible,
    already lineage-validated source row.

    training_label is computed by reusing
    app.schemas.fire_alert_verification.training_label() -- the existing
    Phase 4F1 pure helper -- rather than re-deriving the
    (review_status, outcome) -> label mapping here (Phase 5.1 section D).
    detected_hour_utc/detected_month are derived only from
    row.detected_at_utc; has_valid_burn_permission/
    has_confirmed_normal_source are derived only from whether the
    corresponding id list is nonempty, matching the identical
    bool(valid_permission_ids) idiom already used by
    app/services/heat_source_classification_service.py. Every other
    field is a direct passthrough of an already-authorized source fact.
    """
    label = _training_label(review_status=row.review_status, outcome=row.outcome)
    if label is None:
        raise ValueError("build_dataset_record requires an already-eligible source row")

    return TrainingDatasetRecord(
        dataset_schema_version=DATASET_SCHEMA_VERSION,
        verification_id=row.verification_id,
        alert_id=row.alert_id,
        risk_evaluation_id=row.risk_evaluation_id,
        hotspot_id=row.evaluation_hotspot_id,
        training_label=label,
        provider=row.provider,
        source_dataset=row.source_dataset,
        satellite=row.satellite,
        instrument=row.instrument,
        latitude=row.latitude,
        longitude=row.longitude,
        detected_at_utc=row.detected_at_utc,
        detected_hour_utc=row.detected_at_utc.hour,
        detected_month=row.detected_at_utc.month,
        confidence_normalized=row.confidence_normalized,
        frp=row.frp,
        brightness_primary=row.brightness_primary,
        brightness_secondary=row.brightness_secondary,
        day_night=row.day_night,
        scan=row.scan,
        track=row.track,
        monitoring_area_id=row.monitoring_area_id,
        zone_id=row.zone_id,
        has_valid_burn_permission=bool(row.valid_permission_ids),
        has_confirmed_normal_source=bool(row.confirmed_normal_source_ids),
    )
