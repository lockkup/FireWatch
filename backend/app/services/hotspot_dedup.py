import hashlib
import json
from datetime import datetime, timezone
from decimal import ROUND_HALF_UP, Decimal

from app.integrations.firms.models import NormalizedSatelliteDetection

# Stable, explicit stand-in for a None identity field (satellite/instrument
# are both optional on NormalizedSatelliteDetection). Chosen to be a value
# no real FIRMS satellite/instrument code could ever equal, so it can never
# collide with a real value after canonicalization.
_NONE_SENTINEL = "<NONE>"

_COORDINATE_QUANTUM = Decimal("0.000001")  # 6 decimal places -- Numeric(9,6)
_MEASUREMENT_2DP_QUANTUM = Decimal("0.01")  # Numeric(8,2): frp, brightness_*
_MEASUREMENT_3DP_QUANTUM = Decimal("0.001")  # Numeric(6,3): scan, track


def quantize_coordinate(value: Decimal) -> Decimal:
    """Round to exactly 6 decimal places (matching latitude/longitude's
    Numeric(9,6) storage precision) using ROUND_HALF_UP. The returned
    Decimal -- not a re-derived one -- must be what both the fingerprint
    and the persisted column value are built from, so the two can never
    silently disagree."""
    return value.quantize(_COORDINATE_QUANTUM, rounding=ROUND_HALF_UP)


def quantize_measurement_2dp(value: Decimal | None) -> Decimal | None:
    """Round to 2 decimal places (frp, brightness_primary/secondary --
    Numeric(8,2))."""
    if value is None:
        return None
    return value.quantize(_MEASUREMENT_2DP_QUANTUM, rounding=ROUND_HALF_UP)


def quantize_measurement_3dp(value: Decimal | None) -> Decimal | None:
    """Round to 3 decimal places (scan, track -- Numeric(6,3))."""
    if value is None:
        return None
    return value.quantize(_MEASUREMENT_3DP_QUANTUM, rounding=ROUND_HALF_UP)


def _canonical_text(value: str | None) -> str:
    if value is None:
        return _NONE_SENTINEL
    return value.strip().upper()


def _canonical_timestamp(value: datetime) -> str:
    if value.tzinfo is None:
        raise ValueError("detected_at_utc must be timezone-aware to compute a dedup fingerprint")
    try:
        utc_value = value.astimezone(timezone.utc)
    except (OverflowError, ValueError) as exc:
        raise ValueError(
            "detected_at_utc could not be converted to UTC to compute a dedup fingerprint"
        ) from exc
    utc_value = utc_value.replace(microsecond=0)
    return utc_value.strftime("%Y-%m-%dT%H:%M:%SZ")


def _canonical_coordinate(value: Decimal) -> str:
    quantized = quantize_coordinate(value)
    return f"{quantized:.6f}"


def compute_dedup_fingerprint(detection: NormalizedSatelliteDetection) -> str:
    """Deterministic identity fingerprint for one satellite detection.

    Built only from the fields that identify *which physical detection
    this is* -- provider, source_dataset, satellite, instrument,
    detected_at_utc, latitude, longitude -- in that exact order. Mutable
    scientific measurements (confidence, brightness, FRP, scan, track,
    day_night, provider_version) and anything persistence-specific
    (provider_detection_id, raw_payload, ingestion_run_id,
    monitoring_area_id, is_within_monitoring_scope) are deliberately
    excluded: a later provider correction to those must be able to match
    the same fingerprint and update the existing row rather than create a
    duplicate.

    Returns a 64-character lowercase SHA-256 hex digest, matching
    satellite_hotspot.dedup_fingerprint's CHAR(64) column exactly.
    """
    canonical = [
        _canonical_text(detection.provider),
        _canonical_text(detection.source_dataset),
        _canonical_text(detection.satellite),
        _canonical_text(detection.instrument),
        _canonical_timestamp(detection.detected_at_utc),
        _canonical_coordinate(detection.latitude),
        _canonical_coordinate(detection.longitude),
    ]
    canonical_json = json.dumps(canonical, ensure_ascii=False, separators=(",", ":"))
    return hashlib.sha256(canonical_json.encode("utf-8")).hexdigest()
