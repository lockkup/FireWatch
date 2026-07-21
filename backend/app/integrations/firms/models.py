from dataclasses import dataclass, field
from datetime import datetime, timedelta
from decimal import Decimal
from typing import Literal

from pydantic import BaseModel, ConfigDict, field_validator, model_validator


class BoundingBox(BaseModel):
    """Provider-neutral geographic bounding box.

    Not a database model -- this and every other type in this module live
    outside app/models (the SQLAlchemy persistence package) per the
    Phase 2.2 scope. Only to_firms_param() is FIRMS-specific; the type
    itself and its validation are not tied to any one provider.

    Coordinates are never silently reordered: west >= east or south >=
    north raises rather than swapping the values into a valid order,
    since a caller passing them in the wrong order almost certainly made
    a mistake worth surfacing.
    """

    model_config = ConfigDict(frozen=True, extra="forbid")

    west: float
    south: float
    east: float
    north: float

    @field_validator("west", "east")
    @classmethod
    def _validate_longitude_range(cls, value: float) -> float:
        if not (-180 <= value <= 180):
            raise ValueError("longitude must be between -180 and 180")
        return value

    @field_validator("south", "north")
    @classmethod
    def _validate_latitude_range(cls, value: float) -> float:
        if not (-90 <= value <= 90):
            raise ValueError("latitude must be between -90 and 90")
        return value

    @model_validator(mode="after")
    def _validate_ordering(self) -> "BoundingBox":
        if not self.west < self.east:
            raise ValueError("west must be less than east (coordinates are not reordered)")
        if not self.south < self.north:
            raise ValueError("south must be less than north (coordinates are not reordered)")
        return self

    def to_firms_param(self) -> str:
        """Serialize as the FIRMS Area API expects: west,south,east,north."""
        return f"{self.west},{self.south},{self.east},{self.north}"


class NormalizedSatelliteDetection(BaseModel):
    """Provider-neutral, non-persistent representation of one satellite
    thermal detection.

    Produced by a provider parser (e.g. firms.parser.parse_area_csv)
    before any database write, deduplication, or risk scoring occurs.
    Deliberately excludes a database id and dedup_fingerprint -- those are
    computed later, at the point of persistence (Phase 2.3+), not here.

    Decimal is used for latitude/longitude/brightness/frp/scan/track to
    match the exact decimal representation of the corresponding
    app.models.satellite_hotspot Numeric columns (Numeric(9,6) for
    latitude/longitude, Numeric(8,2) for brightness/frp, Numeric(6,3) for
    scan/track) once these values are eventually persisted.
    """

    model_config = ConfigDict(frozen=True, extra="forbid")

    provider: str
    source_dataset: str
    latitude: Decimal
    longitude: Decimal
    detected_at_utc: datetime
    satellite: str | None = None
    instrument: str | None = None
    # Preserves the provider's original confidence value verbatim (e.g.
    # VIIRS categorical "l"/"n"/"h", or a numeric percentage from other
    # products) -- never overwritten or discarded.
    confidence_raw: str | None = None
    # Only ever set from a provider-supplied numeric value in [0, 100].
    # Categorical VIIRS confidence ("l"/"n"/"h") has no defensible mapping
    # to a number, so it is deliberately left None rather than invented.
    confidence_normalized: int | None = None
    brightness_ti4: Decimal | None = None
    brightness_ti5: Decimal | None = None
    frp: Decimal | None = None
    scan: Decimal | None = None
    track: Decimal | None = None
    day_night: Literal["D", "N"] | None = None
    provider_version: str | None = None

    @field_validator("latitude")
    @classmethod
    def _validate_latitude(cls, value: Decimal) -> Decimal:
        if not (Decimal("-90") <= value <= Decimal("90")):
            raise ValueError("latitude must be between -90 and 90")
        return value

    @field_validator("longitude")
    @classmethod
    def _validate_longitude(cls, value: Decimal) -> Decimal:
        if not (Decimal("-180") <= value <= Decimal("180")):
            raise ValueError("longitude must be between -180 and 180")
        return value

    @field_validator("confidence_normalized")
    @classmethod
    def _validate_confidence_normalized(cls, value: int | None) -> int | None:
        if value is not None and not (0 <= value <= 100):
            raise ValueError("confidence_normalized must be between 0 and 100")
        return value

    @field_validator("detected_at_utc")
    @classmethod
    def _validate_detected_at_utc(cls, value: datetime) -> datetime:
        if value.tzinfo is None or value.utcoffset() != timedelta(0):
            raise ValueError("detected_at_utc must be timezone-aware UTC")
        return value


@dataclass(frozen=True)
class FirmsCsvRowError:
    """One CSV data row that failed to parse into a detection.

    row_number counts from 2 (the header is row 1), matching what a user
    would see if they opened the CSV in a spreadsheet. message never
    contains FIRMS_MAP_KEY -- it only ever describes the row's own
    content, never anything about the request that fetched it.
    """

    row_number: int
    message: str


@dataclass(frozen=True)
class ParsedFirmsDetection:
    """One successfully parsed CSV row, paired with its true source data.

    detection is the normalized, typed, provider-neutral representation
    (see NormalizedSatelliteDetection). raw_payload is the exact
    csv.DictReader mapping for that row, before any stripping,
    normalization, Decimal conversion, or datetime conversion -- this is
    what satellite_hotspot.raw_payload (NOT NULL) is populated from at
    persistence time (Phase 2.3+), so the original provider row is never
    lost or reconstructed from the normalized value. Never contains
    FIRMS_MAP_KEY -- a CSV row has no notion of the map key used to fetch
    it.
    """

    detection: NormalizedSatelliteDetection
    raw_payload: dict[str, str | None]


@dataclass(frozen=True)
class ParsedFirmsCsv:
    """Result of parsing one FIRMS Area CSV response.

    records holds one ParsedFirmsDetection per row that parsed
    successfully, in CSV row order; errors holds one FirmsCsvRowError per
    row that was skipped. A row-level problem never aborts parsing of the
    rest of the file -- only a whole-response problem (missing required
    columns, non-CSV content) raises FirmsCsvFormatError instead of
    returning a ParsedFirmsCsv at all.

    detections is a read-only convenience view over records, preserved for
    backward compatibility with code written against the original
    Phase 2.2 contract (detections: list[NormalizedSatelliteDetection]).
    """

    records: list[ParsedFirmsDetection] = field(default_factory=list)
    errors: list[FirmsCsvRowError] = field(default_factory=list)

    @property
    def detections(self) -> list[NormalizedSatelliteDetection]:
        return [record.detection for record in self.records]
