"""In-memory, fact-only classification of one satellite hotspot against a
zone's registered permanent heat sources and valid burn permissions
(Phase 2.9B -- Heat Source and Burn Permission Classification).

This service NEVER persists anything, NEVER mutates an ORM object, NEVER
suppresses or drops a hotspot, and NEVER computes a numeric risk score --
it only reports facts (spatial footprint match, normal-operating-time
match, normal-FRP-range match, valid burn permit) for a future Phase 3
rule engine to combine. See README.md section 9 ("Rule Engine"), where a
registered factory/regular heat source or a valid burn permit only
*reduces* a rule-based score (e.g. "อยู่ในโรงงานที่ลงทะเบียน -25",
"มีใบอนุญาตเผาที่ยังมีผล -20") -- it is one signal among many, never an
instruction to discard the detection outright.

Never-drop safety rule (README.md section 26 rule 8 and section 31 rule
14: "ต้องไม่ตัดเขตโรงงานหรือกองไฟทั่วไปออกถาวร" / "ต้องไม่ยกเว้นโรงงานหรือ
แหล่งความร้อนถาวรแบบถาวร" -- a factory or permanent heat source must never
be permanently excluded/exempted): HeatSourceClassificationResult.
requires_full_evaluation is unconditionally True in every case this
phase can produce, regardless of how many sources/permits match or how
"normal" they look. A registered source or valid permit is contextual
evidence only, never a suppression instruction. This is enforced by
construction below (the literal `True` is never replaced by a computed
expression) and covered by tests.

Reuses Phase 2.6/2.7's own conventions: Point(longitude, latitude)
ordering, EPSG:4326, and Phase 2.7A's local-equirectangular
metric-circle utility (app/utils/distance_utils.build_metric_circle_polygon)
for the source footprint -- never a duplicated distance formula. A
circle's boundary counts as inside (Polygon.covers()), matching
zone_classification_service's and geometry_service's existing circle/
polygon containment semantics exactly. Unlike zone geometry, a
permanent_heat_source has no geometry_version to key a prepared-geometry
cache by, so no PreparedGeometryCache is used here -- the per-source
circle polygon is cheap to build fresh for the handful of active
sources one zone is expected to have.

The two repositories this service is allowed to call
(PermanentHeatSourceRepository.list_active_by_zone,
BurnPermissionRepository.list_valid_for_zone_at) are both
transaction-neutral (add+flush only, never commit/rollback) -- this
service never calls add/flush/commit/rollback on anything and never
constructs its own database session.
"""

import math
from dataclasses import dataclass
from datetime import datetime, time as time_of_day

from shapely.geometry import Point

from app.models.burn_permission import BurnPermission
from app.models.permanent_heat_source import PermanentHeatSource
from app.repositories.burn_permission_repository import BurnPermissionRepository
from app.repositories.permanent_heat_source_repository import PermanentHeatSourceRepository
from app.utils.distance_utils import DistanceUtilError, build_metric_circle_polygon

# ---- errors -------------------------------------------------------------
#
# Every message below is a short, generic, developer-authored string --
# never the raw invalid value, coordinate, timestamp, or FRP passed in.


class HeatSourceClassificationInputError(ValueError):
    """Base class for every input-validation error this service raises."""


class InvalidZoneIdError(HeatSourceClassificationInputError):
    """zone_id is missing, not an integer, or not positive."""


class InvalidCoordinateError(HeatSourceClassificationInputError):
    """Hotspot latitude/longitude is non-numeric, non-finite, or outside
    its valid EPSG:4326 range."""


class InvalidDetectedAtError(HeatSourceClassificationInputError):
    """detected_at_utc is not a datetime, or is timezone-aware -- Phase
    2.9A's naive-UTC convention (matching satellite_hotspot.detected_at_utc)
    requires a naive value here."""


class InvalidFrpError(HeatSourceClassificationInputError):
    """Hotspot FRP is non-numeric, non-finite, or negative. None
    (missing/unavailable FRP) is always a valid input and never raises."""


# ---- result contract ------------------------------------------------------
#
# time_status / frp_status values.

TIME_STATUS_NOT_CONFIGURED = "not_configured"
TIME_STATUS_INSIDE = "inside"
TIME_STATUS_OUTSIDE = "outside"
# Exactly one of normal_start_time/normal_end_time present -- a state
# the ck_permanent_heat_source_normal_time_paired CHECK constraint
# prevents for a real persisted row. Deliberately distinct from
# TIME_STATUS_NOT_CONFIGURED: the not_configured state is a legitimate,
# approved "unknown" state that never blocks is_confirmed_normal_match,
# whereas this state is a data problem that must always block it.
TIME_STATUS_INVALID_CONFIGURATION = "invalid_configuration"

FRP_STATUS_NOT_CONFIGURED = "not_configured"
FRP_STATUS_INSIDE = "inside"
FRP_STATUS_OUTSIDE = "outside"
FRP_STATUS_UNAVAILABLE = "unavailable"
# Same distinction as TIME_STATUS_INVALID_CONFIGURATION above, for
# ck_permanent_heat_source_normal_frp_paired.
FRP_STATUS_INVALID_CONFIGURATION = "invalid_configuration"

# reason_codes values -- safe categorical strings only, never a raw value.

REASON_WITHIN_FOOTPRINT = "within_footprint"
REASON_OUTSIDE_FOOTPRINT = "outside_footprint"
# The source's stored radius/coordinates could not be read as a usable
# footprint (missing, non-numeric, non-finite, non-positive radius, or a
# latitude/longitude the metric-circle utility itself rejects). Always
# implies within_footprint=False; never exposes the raw stored value.
REASON_INVALID_FOOTPRINT_CONFIGURATION = "invalid_footprint_configuration"
REASON_TIME_NOT_CONFIGURED = "time_not_configured"
REASON_TIME_INSIDE_NORMAL_WINDOW = "time_inside_normal_window"
REASON_TIME_OUTSIDE_NORMAL_WINDOW = "time_outside_normal_window"
REASON_INVALID_TIME_CONFIGURATION = "invalid_time_configuration"
REASON_FRP_NOT_CONFIGURED = "frp_not_configured"
REASON_FRP_INSIDE_NORMAL_RANGE = "frp_inside_normal_range"
REASON_FRP_OUTSIDE_NORMAL_RANGE = "frp_outside_normal_range"
REASON_FRP_UNAVAILABLE_FOR_EVALUATION = "frp_unavailable_for_evaluation"
REASON_INVALID_FRP_CONFIGURATION = "invalid_frp_configuration"
REASON_CONFIRMED_NORMAL_MATCH = "confirmed_normal_match"

_TIME_REASON_BY_STATUS = {
    TIME_STATUS_NOT_CONFIGURED: REASON_TIME_NOT_CONFIGURED,
    TIME_STATUS_INSIDE: REASON_TIME_INSIDE_NORMAL_WINDOW,
    TIME_STATUS_OUTSIDE: REASON_TIME_OUTSIDE_NORMAL_WINDOW,
    TIME_STATUS_INVALID_CONFIGURATION: REASON_INVALID_TIME_CONFIGURATION,
}
_FRP_REASON_BY_STATUS = {
    FRP_STATUS_NOT_CONFIGURED: REASON_FRP_NOT_CONFIGURED,
    FRP_STATUS_INSIDE: REASON_FRP_INSIDE_NORMAL_RANGE,
    FRP_STATUS_OUTSIDE: REASON_FRP_OUTSIDE_NORMAL_RANGE,
    FRP_STATUS_UNAVAILABLE: REASON_FRP_UNAVAILABLE_FOR_EVALUATION,
    FRP_STATUS_INVALID_CONFIGURATION: REASON_INVALID_FRP_CONFIGURATION,
}


@dataclass(frozen=True)
class HeatSourceEvaluation:
    """One active permanent_heat_source row's evaluation against a single
    hotspot. Produced for every active source the repository returns,
    not only footprint matches -- within_footprint=False sources still
    get a row (with time_status/frp_status both "not_configured", since
    time/FRP are only meaningful once the point is inside the source's
    own footprint)."""

    source_id: int
    source_type: str
    within_footprint: bool
    time_status: str
    frp_status: str
    is_confirmed_normal_match: bool
    reason_codes: tuple[str, ...]


@dataclass(frozen=True)
class HeatSourceClassificationResult:
    """Overall fact-only classification of one hotspot for one zone.

    No field here is or ever derives a risk score, a risk adjustment, an
    alert severity, a raw ORM object, raw GeoJSON, raw exception text, or
    a secret. requires_full_evaluation is always True -- see this
    module's docstring for the never-drop safety rule this enforces."""

    zone_id: int
    source_evaluations: tuple[HeatSourceEvaluation, ...]
    footprint_match_source_ids: tuple[int, ...]
    confirmed_normal_source_ids: tuple[int, ...]
    valid_permission_ids: tuple[int, ...]
    has_permanent_source_context: bool
    has_valid_burn_permission: bool
    requires_full_evaluation: bool


# ---- input validation -----------------------------------------------------

_LATITUDE_MIN, _LATITUDE_MAX = -90.0, 90.0
_LONGITUDE_MIN, _LONGITUDE_MAX = -180.0, 180.0


def _validate_zone_id(zone_id: int) -> int:
    if isinstance(zone_id, bool) or not isinstance(zone_id, int) or zone_id <= 0:
        raise InvalidZoneIdError("zone_id must be a positive integer")
    return zone_id


def _validate_coordinate(value: float, *, label: str, low: float, high: float) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise InvalidCoordinateError(f"{label} must be a numeric value")
    if not math.isfinite(value):
        raise InvalidCoordinateError(f"{label} must be a finite number")
    if not (low <= value <= high):
        raise InvalidCoordinateError(f"{label} is outside its valid range")
    return float(value)


def _validate_detected_at_utc(value: datetime) -> datetime:
    if not isinstance(value, datetime):
        raise InvalidDetectedAtError("detected_at_utc must be a datetime")
    if value.tzinfo is not None and value.tzinfo.utcoffset(value) is not None:
        raise InvalidDetectedAtError("detected_at_utc must be naive UTC, not timezone-aware")
    return value


def _validate_frp(value: float | None) -> float | None:
    if value is None:
        return None
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise InvalidFrpError("frp must be a numeric value")
    if not math.isfinite(value):
        raise InvalidFrpError("frp must be a finite number")
    if value < 0:
        raise InvalidFrpError("frp must not be negative")
    return float(value)


# ---- per-source evaluation --------------------------------------------------


def _safe_float(value) -> float | None:
    """Best-effort float conversion that never raises -- used only for
    values read from a stored PermanentHeatSource row, which the
    database's own CHECK constraints normally guarantee are sane. bool
    is rejected explicitly (bool is an int subclass, so float(True) would
    otherwise silently coerce to a "valid" 1.0). Returns None for
    anything that cannot become a finite float; never raises."""
    if value is None or isinstance(value, bool):
        return None
    try:
        converted = float(value)
    except (TypeError, ValueError):
        return None
    if not math.isfinite(converted):
        return None
    return converted


def _point_within_source_footprint(point: Point, source: PermanentHeatSource) -> tuple[bool, bool]:
    """Returns (within_footprint, is_malformed).

    Defensive only -- the permanent_heat_source CHECK constraint
    (radius_meter > 0) and its latitude/longitude range already prevent
    an unusable footprint for a real persisted row. A malformed
    in-memory radius or coordinate (None, bool, non-numeric, non-finite,
    non-positive radius, or an out-of-range latitude/longitude the
    metric-circle utility itself rejects) must never crash evaluation of
    the whole hotspot -- it is simply never a footprint match, reported
    distinctly via is_malformed so the caller can use a safe
    "invalid_footprint_configuration" reason instead of the ordinary
    "outside_footprint" one. Only the concrete DistanceUtilError the
    metric-circle utility itself raises is caught here -- never a broad
    `except Exception`.
    """
    latitude = _safe_float(source.latitude)
    longitude = _safe_float(source.longitude)
    radius_meter = _safe_float(source.radius_meter)
    if latitude is None or longitude is None or radius_meter is None or radius_meter <= 0:
        return False, True

    try:
        circle_polygon = build_metric_circle_polygon(
            longitude=longitude, latitude=latitude, radius_meter=radius_meter
        )
    except DistanceUtilError:
        return False, True

    return circle_polygon.covers(point), False


def _evaluate_time_status(source: PermanentHeatSource, detected_time: time_of_day) -> str:
    start = source.normal_start_time
    end = source.normal_end_time
    if start is None and end is None:
        return TIME_STATUS_NOT_CONFIGURED
    if start is None or end is None:
        # Exactly one NULL violates
        # ck_permanent_heat_source_normal_time_paired and cannot occur
        # for a real persisted row -- unlike both-NULL, this is never
        # treated as the neutral not_configured state (which would not
        # block is_confirmed_normal_match).
        return TIME_STATUS_INVALID_CONFIGURATION

    if start <= end:
        inside = start <= detected_time <= end
    else:
        # Overnight window (e.g. 22:00-04:00): inside means at/after
        # start OR at/before end, both boundaries inclusive.
        inside = detected_time >= start or detected_time <= end
    return TIME_STATUS_INSIDE if inside else TIME_STATUS_OUTSIDE


def _evaluate_frp_status(source: PermanentHeatSource, frp: float | None) -> str:
    frp_min = source.normal_frp_min
    frp_max = source.normal_frp_max
    if frp_min is None and frp_max is None:
        return FRP_STATUS_NOT_CONFIGURED
    if frp_min is None or frp_max is None:
        # Same reasoning as _evaluate_time_status above, for
        # ck_permanent_heat_source_normal_frp_paired.
        return FRP_STATUS_INVALID_CONFIGURATION
    if frp is None:
        return FRP_STATUS_UNAVAILABLE
    if float(frp_min) <= frp <= float(frp_max):
        return FRP_STATUS_INSIDE
    return FRP_STATUS_OUTSIDE


def _build_reason_codes(
    *, within_footprint: bool, footprint_malformed: bool, time_status: str, frp_status: str, is_confirmed: bool
) -> tuple[str, ...]:
    if footprint_malformed:
        codes = [REASON_INVALID_FOOTPRINT_CONFIGURATION]
    elif within_footprint:
        codes = [REASON_WITHIN_FOOTPRINT]
    else:
        codes = [REASON_OUTSIDE_FOOTPRINT]

    if within_footprint:
        codes.append(_TIME_REASON_BY_STATUS[time_status])
        codes.append(_FRP_REASON_BY_STATUS[frp_status])
    if is_confirmed:
        codes.append(REASON_CONFIRMED_NORMAL_MATCH)
    return tuple(codes)


def _evaluate_source(source: PermanentHeatSource, *, point: Point, detected_time: time_of_day, frp: float | None) -> HeatSourceEvaluation:
    within, footprint_malformed = _point_within_source_footprint(point, source)

    if within:
        time_status = _evaluate_time_status(source, detected_time)
        frp_status = _evaluate_frp_status(source, frp)
    else:
        # Time/FRP are only meaningful once the point is inside this
        # source's own footprint -- an out-of-footprint (or
        # footprint-malformed) source is never evaluated against them.
        time_status = TIME_STATUS_NOT_CONFIGURED
        frp_status = FRP_STATUS_NOT_CONFIGURED

    is_confirmed_normal_match = (
        within
        and time_status not in (TIME_STATUS_OUTSIDE, TIME_STATUS_INVALID_CONFIGURATION)
        and frp_status not in (FRP_STATUS_OUTSIDE, FRP_STATUS_UNAVAILABLE, FRP_STATUS_INVALID_CONFIGURATION)
    )

    reason_codes = _build_reason_codes(
        within_footprint=within,
        footprint_malformed=footprint_malformed,
        time_status=time_status,
        frp_status=frp_status,
        is_confirmed=is_confirmed_normal_match,
    )

    return HeatSourceEvaluation(
        source_id=source.source_id,
        source_type=source.source_type,
        within_footprint=within,
        time_status=time_status,
        frp_status=frp_status,
        is_confirmed_normal_match=is_confirmed_normal_match,
        reason_codes=reason_codes,
    )


# ---- service ---------------------------------------------------------------


class HeatSourceClassificationService:
    """Fact-only classifier for one hotspot against one zone's registered
    permanent heat sources and currently-valid burn permissions.

    Both repositories are injected (matching this project's existing
    constructor-injection convention, e.g. AuditService) -- this service
    never constructs its own database session and never calls anything
    on either repository beyond the two read-only listing methods below.
    """

    def __init__(
        self,
        *,
        permanent_heat_source_repository: PermanentHeatSourceRepository,
        burn_permission_repository: BurnPermissionRepository,
    ) -> None:
        self._permanent_heat_source_repository = permanent_heat_source_repository
        self._burn_permission_repository = burn_permission_repository

    def classify(
        self,
        *,
        zone_id: int,
        latitude: float,
        longitude: float,
        detected_at_utc: datetime,
        frp: float | None = None,
    ) -> HeatSourceClassificationResult:
        zone_id = _validate_zone_id(zone_id)
        latitude = _validate_coordinate(latitude, label="latitude", low=_LATITUDE_MIN, high=_LATITUDE_MAX)
        longitude = _validate_coordinate(longitude, label="longitude", low=_LONGITUDE_MIN, high=_LONGITUDE_MAX)
        detected_at_utc = _validate_detected_at_utc(detected_at_utc)
        frp = _validate_frp(frp)

        point = Point(longitude, latitude)
        detected_time = detected_at_utc.time()

        sources: list[PermanentHeatSource] = self._permanent_heat_source_repository.list_active_by_zone(zone_id)
        permits: list[BurnPermission] = self._burn_permission_repository.list_valid_for_zone_at(
            zone_id, detected_at_utc
        )

        evaluations: list[HeatSourceEvaluation] = []
        footprint_match_source_ids: list[int] = []
        confirmed_normal_source_ids: list[int] = []

        for source in sources:
            evaluation = _evaluate_source(source, point=point, detected_time=detected_time, frp=frp)
            evaluations.append(evaluation)
            if evaluation.within_footprint:
                footprint_match_source_ids.append(evaluation.source_id)
            if evaluation.is_confirmed_normal_match:
                confirmed_normal_source_ids.append(evaluation.source_id)

        valid_permission_ids = tuple(permit.permission_id for permit in permits)

        return HeatSourceClassificationResult(
            zone_id=zone_id,
            source_evaluations=tuple(evaluations),
            footprint_match_source_ids=tuple(footprint_match_source_ids),
            confirmed_normal_source_ids=tuple(confirmed_normal_source_ids),
            valid_permission_ids=valid_permission_ids,
            has_permanent_source_context=bool(footprint_match_source_ids),
            has_valid_burn_permission=bool(valid_permission_ids),
            # Never conditional -- see this module's docstring
            # ("Never-drop safety rule"). A registered source or valid
            # permit is contextual evidence for a future rule engine,
            # never an instruction to discard, suppress, skip, or
            # permanently exempt a hotspot.
            requires_full_evaluation=True,
        )
