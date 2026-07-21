import csv
import io
from datetime import date as date_cls
from datetime import datetime, timezone
from decimal import Decimal, InvalidOperation

from pydantic import ValidationError

from app.integrations.firms.exceptions import FirmsCsvFormatError
from app.integrations.firms.models import (
    FirmsCsvRowError,
    NormalizedSatelliteDetection,
    ParsedFirmsCsv,
    ParsedFirmsDetection,
)

# Required in the CSV header for the response to be usable at all. Every
# other recognized column is optional -- if absent from the header, its
# value is simply always None. instrument is required per the official
# NASA FIRMS VIIRS Area API CSV column list (latitude, longitude,
# bright_ti4, scan, track, acq_date, acq_time, satellite, instrument,
# confidence, version, bright_ti5, frp, daynight) -- it is read directly
# from each row, never derived from source_dataset.
_REQUIRED_COLUMNS = ("latitude", "longitude", "acq_date", "acq_time", "instrument")


def _normalize_blank(value: str | None) -> str | None:
    """Blank/whitespace-only cells become None; everything else is stripped."""
    if value is None:
        return None
    stripped = value.strip()
    return stripped if stripped else None


def _parse_decimal(value: str | None) -> Decimal | None:
    normalized = _normalize_blank(value)
    if normalized is None:
        return None
    try:
        return Decimal(normalized)
    except InvalidOperation as exc:
        raise ValueError(f"not a valid decimal: {normalized!r}") from exc


def _parse_acq_time(raw: str) -> tuple[int, int]:
    """Parse a FIRMS acq_time cell ("5", "45", "630", "1425", ...) into
    (hour, minute), left-zero-padded to HHMM before splitting."""
    digits = raw.strip()
    if not digits.isdigit() or not (1 <= len(digits) <= 4):
        raise ValueError(f"invalid acq_time: {raw!r}")
    padded = digits.zfill(4)
    hour, minute = int(padded[:2]), int(padded[2:])
    if not (0 <= hour <= 23):
        raise ValueError(f"invalid acq_time hour: {raw!r}")
    if not (0 <= minute <= 59):
        raise ValueError(f"invalid acq_time minute: {raw!r}")
    return hour, minute


def _parse_confidence(raw: str | None) -> tuple[str | None, int | None]:
    confidence_raw = _normalize_blank(raw)
    if confidence_raw is None:
        return None, None
    # Only a clean integer in [0, 100] is a defensible numeric confidence.
    # Categorical VIIRS values ("l", "n", "h") are preserved in
    # confidence_raw but never mapped to an invented number.
    if confidence_raw.isdigit():
        candidate = int(confidence_raw)
        if 0 <= candidate <= 100:
            return confidence_raw, candidate
    return confidence_raw, None


def _parse_row(
    row: dict[str, str | None], *, provider: str, source_dataset: str
) -> NormalizedSatelliteDetection:
    latitude = _parse_decimal(row.get("latitude"))
    longitude = _parse_decimal(row.get("longitude"))
    if latitude is None or longitude is None:
        raise ValueError("latitude and longitude are required")

    acq_date_raw = _normalize_blank(row.get("acq_date"))
    acq_time_raw = _normalize_blank(row.get("acq_time"))
    if acq_date_raw is None or acq_time_raw is None:
        raise ValueError("acq_date and acq_time are required")

    # instrument is a required column in the official FIRMS VIIRS Area API
    # CSV -- read directly from the row, never derived from
    # source_dataset. A present-but-blank cell is rejected the same as a
    # missing required coordinate/timestamp.
    instrument = _normalize_blank(row.get("instrument"))
    if instrument is None:
        raise ValueError("instrument is required")

    acquisition_date = date_cls.fromisoformat(acq_date_raw)
    hour, minute = _parse_acq_time(acq_time_raw)
    detected_at_utc = datetime(
        acquisition_date.year,
        acquisition_date.month,
        acquisition_date.day,
        hour,
        minute,
        tzinfo=timezone.utc,
    )

    confidence_raw, confidence_normalized = _parse_confidence(row.get("confidence"))

    try:
        return NormalizedSatelliteDetection(
            provider=provider,
            source_dataset=source_dataset,
            latitude=latitude,
            longitude=longitude,
            detected_at_utc=detected_at_utc,
            satellite=_normalize_blank(row.get("satellite")),
            instrument=instrument,
            confidence_raw=confidence_raw,
            confidence_normalized=confidence_normalized,
            brightness_ti4=_parse_decimal(row.get("bright_ti4")),
            brightness_ti5=_parse_decimal(row.get("bright_ti5")),
            frp=_parse_decimal(row.get("frp")),
            scan=_parse_decimal(row.get("scan")),
            track=_parse_decimal(row.get("track")),
            day_night=_normalize_blank(row.get("daynight")),
            provider_version=_normalize_blank(row.get("version")),
        )
    except ValidationError as exc:
        # Re-raised as ValueError so the single except clause in
        # parse_area_csv's row loop can treat every row-level failure
        # uniformly; the original pydantic error text (which never
        # contains request/key information -- it only echoes back field
        # values from this CSV row) is preserved in the message.
        raise ValueError(str(exc)) from exc


def parse_area_csv(csv_text: str, *, provider: str, source_dataset: str) -> ParsedFirmsCsv:
    """Parse a NASA FIRMS Area CSV response body.

    Uses csv.DictReader keyed by header name (never fixed column
    positions), so column order in the response does not matter and an
    unrecognized extra column is simply ignored.

    Raises FirmsCsvFormatError for whole-response problems (content that
    is not CSV at all, or missing one of the required columns) -- nothing
    can be salvaged from those. Per-row problems (bad coordinates, bad
    acquisition timestamp, an out-of-range value) instead skip just that
    row and record it in the returned ParsedFirmsCsv.errors.
    """
    if not csv_text:
        raise FirmsCsvFormatError("empty response body")

    # Strip a UTF-8 BOM if present, then normalize CRLF/LF for the initial
    # content sniff below (csv.DictReader handles both line endings on its
    # own once past this check).
    bom = chr(0xFEFF)
    text = csv_text.lstrip(bom)
    stripped = text.strip()
    if not stripped:
        raise FirmsCsvFormatError("empty CSV response")

    lowered = stripped.lstrip().lower()
    if lowered.startswith("<"):
        raise FirmsCsvFormatError("response does not look like CSV (HTML content detected)")
    if stripped[0] in "{[":
        raise FirmsCsvFormatError("response does not look like CSV (JSON content detected)")

    reader = csv.DictReader(io.StringIO(text))
    fieldnames = reader.fieldnames or []
    missing_columns = [name for name in _REQUIRED_COLUMNS if name not in fieldnames]
    if missing_columns:
        raise FirmsCsvFormatError(
            f"missing required column(s): {', '.join(missing_columns)}"
        )

    records: list[ParsedFirmsDetection] = []
    errors: list[FirmsCsvRowError] = []
    for row_number, row in enumerate(reader, start=2):  # header is row 1
        # A fresh dict, captured before any stripping/normalization/type
        # conversion, so it holds the exact csv.DictReader values for this
        # row (including blank strings and surrounding whitespace) and is
        # immune to any later mutation of the reader's own row object.
        raw_payload = dict(row)
        try:
            detection = _parse_row(row, provider=provider, source_dataset=source_dataset)
        except ValueError as exc:
            errors.append(FirmsCsvRowError(row_number=row_number, message=str(exc)))
            continue
        records.append(ParsedFirmsDetection(detection=detection, raw_payload=raw_payload))

    return ParsedFirmsCsv(records=records, errors=errors)
