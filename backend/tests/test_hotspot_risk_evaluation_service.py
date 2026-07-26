from datetime import datetime
from decimal import Decimal
from pathlib import Path

import pytest
from sqlalchemy.exc import IntegrityError, OperationalError

from app.models.area_type import AreaType
from app.models.hotspot_risk_evaluation import HotspotRiskEvaluation
from app.models.monitoring_area import MonitoringArea
from app.models.monitoring_zone import MonitoringZone
from app.models.risk_scoring_policy import RiskScoringPolicyRecord
from app.models.satellite_hotspot import SatelliteHotspot
from app.repositories.hotspot_risk_evaluation_repository import HotspotRiskEvaluationRepository
from app.rules.risk_rule_engine import build_phase3a_v1_policy
from app.services.geometry_service import PreparedGeometryCache, validate_and_canonicalize_boundary
from app.services.heat_source_classification_service import (
    HeatSourceClassificationResult,
    HeatSourceEvaluation,
)
from app.services.hotspot_risk_evaluation_service import (
    HotspotNotFoundForEvaluationError,
    HotspotRiskEvaluationPersistenceError,
    HotspotRiskEvaluationService,
    MissingActiveRiskPolicyForEvaluationError,
)
from app.services.risk_scoring_policy_service import MissingActiveRiskPolicyError
from app.services.zone_classification_service import validate_and_canonicalize_zone_geometry

# ---- Synthetic, fictional geometry fixtures only -- arbitrary
# round-number rectangles, not real administrative/zone data. Matches
# tests/test_geometry_service_containment.py and
# tests/test_zone_classification_service.py's own established
# conventions: plain in-memory ORM objects, no engine, no database.

POLICY = build_phase3a_v1_policy()


def _square(x0: float, y0: float, x1: float, y1: float) -> dict:
    return {
        "type": "Polygon",
        "coordinates": [[[x0, y0], [x1, y0], [x1, y1], [x0, y1], [x0, y0]]],
    }


def _area(area_id: int, geojson: dict, *, is_active: bool = True) -> MonitoringArea:
    validated = validate_and_canonicalize_boundary(geojson)
    return MonitoringArea(
        monitoring_area_id=area_id,
        area_code=f"AREA-{area_id}",
        area_name="Synthetic Area",
        province_name="Synthetic Province",
        district_name="Synthetic District",
        boundary_geojson=validated.canonical_geojson,
        boundary_source="synthetic-fixture",
        boundary_version=validated.boundary_version,
        buffer_meter=0,
        is_active=is_active,
    )


def _zone(
    zone_id: int,
    area_id: int,
    area_type_id: int,
    geojson: dict,
    *,
    priority: int = 0,
    risk_score_adjustment: int = 0,
    is_active: bool = True,
) -> MonitoringZone:
    validated = validate_and_canonicalize_zone_geometry(geometry_type="polygon", geojson=geojson)
    return MonitoringZone(
        zone_id=zone_id,
        monitoring_area_id=area_id,
        area_type_id=area_type_id,
        zone_name=f"Zone {zone_id}",
        geometry_type=validated.geometry_type,
        geometry_geojson=validated.canonical_geojson,
        geometry_version=validated.geometry_version,
        center_latitude=validated.center_latitude,
        center_longitude=validated.center_longitude,
        radius_meter=None,
        buffer_meter=None,
        risk_score_adjustment=risk_score_adjustment,
        priority=priority,
        is_active=is_active,
    )


def _area_type(area_type_id: int, default_risk_score: int = 40) -> AreaType:
    return AreaType(
        area_type_id=area_type_id,
        type_code=f"TYPE-{area_type_id}",
        type_name="Synthetic Type",
        default_risk_score=default_risk_score,
        is_active=True,
    )


def _hotspot(hotspot_id: int, *, latitude: float, longitude: float, frp=None) -> SatelliteHotspot:
    return SatelliteHotspot(
        hotspot_id=hotspot_id,
        provider="NASA_FIRMS",
        source_dataset="VIIRS_NOAA20_NRT",
        provider_detection_id=None,
        satellite="N20",
        instrument="VIIRS",
        latitude=Decimal(str(latitude)),
        longitude=Decimal(str(longitude)),
        acquisition_date=datetime(2026, 7, 26).date(),
        acquisition_time_raw="0830",
        detected_at_utc=datetime(2026, 7, 26, 8, 30, 0),
        confidence_raw="n",
        confidence_normalized=None,
        frp=Decimal(str(frp)) if frp is not None else None,
        brightness_primary=None,
        brightness_secondary=None,
        day_night="D",
        scan=None,
        track=None,
        provider_version="2.0NRT",
        raw_payload={},
        monitoring_area_id=None,
        is_within_monitoring_scope=False,
        ingestion_run_id=1,
        dedup_fingerprint=f"{hotspot_id:064d}",
        created_at=datetime(2026, 7, 26, 8, 35, 0),
        updated_at=datetime(2026, 7, 26, 8, 35, 0),
    )


# ---- fake collaborators -----------------------------------------------


class _FakeHotspotRepository:
    def __init__(self, hotspots: list[SatelliteHotspot]) -> None:
        self._by_id = {h.hotspot_id: h for h in hotspots}

    def get_by_id(self, hotspot_id: int) -> SatelliteHotspot | None:
        return self._by_id.get(hotspot_id)


class _FakeMonitoringAreaRepository:
    def __init__(self, areas: list[MonitoringArea]) -> None:
        self._areas = areas
        self.call_count = 0

    def list_active_with_boundary(self) -> list[MonitoringArea]:
        self.call_count += 1
        return [a for a in self._areas if a.is_active and a.boundary_geojson is not None]


class _FakeMonitoringZoneRepository:
    def __init__(self, zones: list[MonitoringZone]) -> None:
        self._zones = zones

    def list_active_for_monitoring_area(self, monitoring_area_id: int) -> list[MonitoringZone]:
        return [
            z for z in self._zones if z.monitoring_area_id == monitoring_area_id and z.is_active
        ]


class _FakeAreaTypeRepository:
    def __init__(self, area_types: list[AreaType]) -> None:
        self._by_id = {a.area_type_id: a for a in area_types}

    def get_by_id(self, area_type_id: int) -> AreaType | None:
        return self._by_id.get(area_type_id)


class _FakePolicyRepository:
    def __init__(self, record: RiskScoringPolicyRecord | None) -> None:
        self._record = record
        self.call_count = 0

    def get_active(self) -> RiskScoringPolicyRecord | None:
        self.call_count += 1
        return self._record


class _FakePolicyService:
    def __init__(self, policy=POLICY, error: Exception | None = None) -> None:
        self._policy = policy
        self._error = error
        self.call_count = 0

    def load_active_policy(self):
        self.call_count += 1
        if self._error is not None:
            raise self._error
        return self._policy


class _FakeHeatSourceClassifier:
    def __init__(self, result: HeatSourceClassificationResult) -> None:
        self._result = result
        self.calls: list[dict] = []

    def classify(self, **kwargs) -> HeatSourceClassificationResult:
        self.calls.append(kwargs)
        return self._result


def _empty_heat_result(zone_id: int) -> HeatSourceClassificationResult:
    return HeatSourceClassificationResult(
        zone_id=zone_id,
        source_evaluations=(),
        footprint_match_source_ids=(),
        confirmed_normal_source_ids=(),
        valid_permission_ids=(),
        has_permanent_source_context=False,
        has_valid_burn_permission=False,
        requires_full_evaluation=True,
    )


def _source_context_heat_result(zone_id: int) -> HeatSourceClassificationResult:
    evaluation = HeatSourceEvaluation(
        source_id=11,
        source_type="factory",
        within_footprint=True,
        time_status="inside",
        frp_status="inside",
        is_confirmed_normal_match=True,
        reason_codes=("within_footprint", "time_inside_normal_window", "frp_inside_normal_range", "confirmed_normal_match"),
    )
    return HeatSourceClassificationResult(
        zone_id=zone_id,
        source_evaluations=(evaluation,),
        footprint_match_source_ids=(11,),
        confirmed_normal_source_ids=(11,),
        valid_permission_ids=(),
        has_permanent_source_context=True,
        has_valid_burn_permission=False,
        requires_full_evaluation=True,
    )


def _permission_context_heat_result(zone_id: int) -> HeatSourceClassificationResult:
    return HeatSourceClassificationResult(
        zone_id=zone_id,
        source_evaluations=(),
        footprint_match_source_ids=(),
        confirmed_normal_source_ids=(),
        valid_permission_ids=(21,),
        has_permanent_source_context=False,
        has_valid_burn_permission=True,
        requires_full_evaluation=True,
    )


def _combined_heat_result(zone_id: int) -> HeatSourceClassificationResult:
    evaluation = HeatSourceEvaluation(
        source_id=11,
        source_type="factory",
        within_footprint=True,
        time_status="inside",
        frp_status="inside",
        is_confirmed_normal_match=True,
        reason_codes=("within_footprint", "time_inside_normal_window", "frp_inside_normal_range", "confirmed_normal_match"),
    )
    return HeatSourceClassificationResult(
        zone_id=zone_id,
        source_evaluations=(evaluation,),
        footprint_match_source_ids=(11,),
        confirmed_normal_source_ids=(11,),
        valid_permission_ids=(21,),
        has_permanent_source_context=True,
        has_valid_burn_permission=True,
        requires_full_evaluation=True,
    )


class _NoOpNestedTransaction:
    def __enter__(self) -> "_NoOpNestedTransaction":
        return self

    def __exit__(self, exc_type, exc, tb) -> bool:
        return False


def _flatten_predicates(whereclause) -> dict:
    clauses = getattr(whereclause, "clauses", None)
    if clauses is not None:
        predicates: dict = {}
        for clause in clauses:
            predicates.update(_flatten_predicates(clause))
        return predicates
    return {whereclause.left.key: whereclause.right.value}


class FakeSession:
    """Purpose-built in-memory stand-in for sqlalchemy.orm.Session,
    matching tests/test_hotspot_risk_evaluation_repository.py's own
    FakeSession -- no real engine, no real database connection."""

    def __init__(self) -> None:
        self.commit_count = 0
        self.rollback_count = 0
        self._pending: list = []
        self._evaluations: dict[int, HotspotRiskEvaluation] = {}
        self._next_evaluation_id = 1
        self.force_integrity_error_on_next_flush = False
        self.force_deadlock_on_next_flush = False
        self.force_error_on_next_flush: Exception | None = None

    def add(self, obj) -> None:
        self._pending.append(obj)

    def flush(self) -> None:
        for obj in list(self._pending):
            if not isinstance(obj, HotspotRiskEvaluation):
                continue
            if self.force_error_on_next_flush is not None:
                error = self.force_error_on_next_flush
                self.force_error_on_next_flush = None
                self._pending.remove(obj)
                raise error
            if self.force_deadlock_on_next_flush:
                # A concurrent insert race that resolves as an InnoDB
                # deadlock rather than a clean duplicate-key rejection --
                # the same "someone else already committed this exact
                # identity" scenario, surfaced as OperationalError
                # instead of IntegrityError.
                self.force_deadlock_on_next_flush = False
                self._pending.remove(obj)
                winner = HotspotRiskEvaluation(
                    evaluation_id=8888,
                    hotspot_id=obj.hotspot_id,
                    policy_id=obj.policy_id,
                    policy_version=obj.policy_version,
                    input_fingerprint=obj.input_fingerprint,
                    evaluation_status=obj.evaluation_status,
                    monitoring_area_id=obj.monitoring_area_id,
                    zone_id=obj.zone_id,
                    base_score=obj.base_score,
                    zone_adjustment=obj.zone_adjustment,
                    raw_score=obj.raw_score,
                    final_score=obj.final_score,
                    risk_level=obj.risk_level,
                    contributions=obj.contributions,
                    reason_codes=obj.reason_codes,
                    confirmed_normal_source_ids=obj.confirmed_normal_source_ids,
                    valid_permission_ids=obj.valid_permission_ids,
                    requires_full_evaluation=obj.requires_full_evaluation,
                )
                self._evaluations[8888] = winner
                raise OperationalError(
                    "INSERT INTO hotspot_risk_evaluation ...",
                    {},
                    Exception("Deadlock found when trying to get lock; try restarting transaction"),
                )
            if self.force_integrity_error_on_next_flush:
                self.force_integrity_error_on_next_flush = False
                self._pending.remove(obj)
                # Simulate a concurrent transaction having already
                # committed the exact same identity just before this
                # flush -- the "winner" the caller's re-select must find.
                winner = HotspotRiskEvaluation(
                    evaluation_id=9999,
                    hotspot_id=obj.hotspot_id,
                    policy_id=obj.policy_id,
                    policy_version=obj.policy_version,
                    input_fingerprint=obj.input_fingerprint,
                    evaluation_status=obj.evaluation_status,
                    monitoring_area_id=obj.monitoring_area_id,
                    zone_id=obj.zone_id,
                    base_score=obj.base_score,
                    zone_adjustment=obj.zone_adjustment,
                    raw_score=obj.raw_score,
                    final_score=obj.final_score,
                    risk_level=obj.risk_level,
                    contributions=obj.contributions,
                    reason_codes=obj.reason_codes,
                    confirmed_normal_source_ids=obj.confirmed_normal_source_ids,
                    valid_permission_ids=obj.valid_permission_ids,
                    requires_full_evaluation=obj.requires_full_evaluation,
                )
                self._evaluations[9999] = winner
                raise IntegrityError(
                    "INSERT INTO hotspot_risk_evaluation ...",
                    {},
                    Exception("Duplicate entry for key 'uq_hotspot_risk_evaluation_identity'"),
                )
            duplicate = any(
                e.hotspot_id == obj.hotspot_id
                and e.policy_id == obj.policy_id
                and e.input_fingerprint == obj.input_fingerprint
                for e in self._evaluations.values()
            )
            if duplicate:
                self._pending.remove(obj)
                raise IntegrityError(
                    "INSERT INTO hotspot_risk_evaluation ...",
                    {},
                    Exception("Duplicate entry for key 'uq_hotspot_risk_evaluation_identity'"),
                )
            if obj.evaluation_id is None:
                obj.evaluation_id = self._next_evaluation_id
                self._next_evaluation_id += 1
            self._evaluations[obj.evaluation_id] = obj
            self._pending.remove(obj)

    def scalar(self, stmt):
        predicates = _flatten_predicates(stmt.whereclause)
        for row in self._evaluations.values():
            if all(getattr(row, key) == value for key, value in predicates.items()):
                return row
        return None

    def begin_nested(self) -> _NoOpNestedTransaction:
        return _NoOpNestedTransaction()

    def commit(self) -> None:
        self.commit_count += 1

    def rollback(self) -> None:
        self.rollback_count += 1
        self._pending.clear()


# ---- standard fixture: one area, one zone, one area type ----------------

AREA_ID = 1
ZONE_ID = 1
AREA_TYPE_ID = 1
POLICY_RECORD = RiskScoringPolicyRecord(
    policy_id=1,
    policy_version=POLICY.policy_version,
    score_min=POLICY.score_min,
    score_max=POLICY.score_max,
    permanent_source_adjustment=POLICY.permanent_source_adjustment,
    burn_permission_adjustment=POLICY.burn_permission_adjustment,
    is_active=True,
)

_AREA_GEOJSON = _square(100.0, 18.0, 101.0, 19.0)
_ZONE_GEOJSON = _square(100.4, 18.4, 100.6, 18.6)
_INSIDE_ZONE_POINT = (100.5, 18.5)  # (longitude, latitude)
_INSIDE_AREA_OUTSIDE_ZONE_POINT = (100.1, 18.1)
_OUTSIDE_EVERYTHING_POINT = (150.0, 40.0)


def _build_service(
    session: FakeSession,
    *,
    hotspots: list[SatelliteHotspot],
    areas: list[MonitoringArea] | None = None,
    zones: list[MonitoringZone] | None = None,
    area_types: list[AreaType] | None = None,
    heat_source_result: HeatSourceClassificationResult | None = None,
    policy_record: RiskScoringPolicyRecord | None = POLICY_RECORD,
    policy_error: Exception | None = None,
) -> tuple[HotspotRiskEvaluationService, _FakePolicyService, _FakePolicyRepository, _FakeHeatSourceClassifier, _FakeMonitoringAreaRepository]:
    if areas is None:
        areas = [_area(AREA_ID, _AREA_GEOJSON)]
    if zones is None:
        zones = [_zone(ZONE_ID, AREA_ID, AREA_TYPE_ID, _ZONE_GEOJSON, risk_score_adjustment=5)]
    if area_types is None:
        area_types = [_area_type(AREA_TYPE_ID, default_risk_score=40)]
    if heat_source_result is None:
        heat_source_result = _empty_heat_result(ZONE_ID)

    policy_service = _FakePolicyService(error=policy_error)
    policy_repository = _FakePolicyRepository(policy_record)
    heat_classifier = _FakeHeatSourceClassifier(heat_source_result)
    area_repository = _FakeMonitoringAreaRepository(areas)

    service = HotspotRiskEvaluationService(
        session,
        hotspot_repository=_FakeHotspotRepository(hotspots),
        evaluation_repository=HotspotRiskEvaluationRepository(session),
        monitoring_area_repository=area_repository,
        monitoring_zone_repository=_FakeMonitoringZoneRepository(zones),
        area_type_repository=_FakeAreaTypeRepository(area_types),
        policy_repository=policy_repository,
        policy_service=policy_service,
        heat_source_classification_service=heat_classifier,
        area_geometry_cache=PreparedGeometryCache(),
        zone_geometry_cache=PreparedGeometryCache(),
    )
    return service, policy_service, policy_repository, heat_classifier, area_repository


# ============================================================================
# scored evaluation
# ============================================================================


def test_scored_evaluation_inside_zone():
    session = FakeSession()
    hotspot = _hotspot(1, longitude=_INSIDE_ZONE_POINT[0], latitude=_INSIDE_ZONE_POINT[1])
    service, *_ = _build_service(session, hotspots=[hotspot])

    results = service.evaluate_many([1])

    row = results[0]
    assert row.evaluation_status == "scored"
    assert row.monitoring_area_id == AREA_ID
    assert row.zone_id == ZONE_ID
    assert row.base_score == 40
    assert row.zone_adjustment == 5
    assert row.raw_score == 45
    assert row.final_score == 45
    assert row.risk_level == "watch"
    assert row.requires_full_evaluation is True
    assert row.policy_id == POLICY_RECORD.policy_id
    assert row.policy_version == POLICY.policy_version
    assert len(row.input_fingerprint) == 64


# ============================================================================
# outside all monitoring areas
# ============================================================================


def test_outside_all_monitoring_areas():
    session = FakeSession()
    hotspot = _hotspot(
        1, longitude=_OUTSIDE_EVERYTHING_POINT[0], latitude=_OUTSIDE_EVERYTHING_POINT[1]
    )
    service, *_ = _build_service(session, hotspots=[hotspot])

    row = service.evaluate_many([1])[0]

    assert row.evaluation_status == "outside_monitoring_scope"
    assert row.reason_codes == ["outside_all_monitoring_areas"]
    assert row.monitoring_area_id is None
    assert row.zone_id is None
    assert row.base_score is None
    assert row.final_score is None
    assert row.risk_level is None
    assert row.requires_full_evaluation is True


# ============================================================================
# inside area with no zone
# ============================================================================


def test_inside_area_with_no_matching_zone():
    session = FakeSession()
    hotspot = _hotspot(
        1,
        longitude=_INSIDE_AREA_OUTSIDE_ZONE_POINT[0],
        latitude=_INSIDE_AREA_OUTSIDE_ZONE_POINT[1],
    )
    service, *_ = _build_service(session, hotspots=[hotspot])

    row = service.evaluate_many([1])[0]

    assert row.evaluation_status == "outside_monitoring_scope"
    assert row.reason_codes == ["no_matching_zone"]
    assert row.monitoring_area_id == AREA_ID
    assert row.zone_id is None
    assert row.base_score is None
    assert row.final_score is None


# ============================================================================
# ambiguous monitoring areas
# ============================================================================


def test_ambiguous_monitoring_areas():
    session = FakeSession()
    overlapping = _area(2, _square(100.4, 18.4, 100.6, 18.6))
    hotspot = _hotspot(1, longitude=_INSIDE_ZONE_POINT[0], latitude=_INSIDE_ZONE_POINT[1])
    service, *_ = _build_service(
        session, hotspots=[hotspot], areas=[_area(AREA_ID, _AREA_GEOJSON), overlapping]
    )

    row = service.evaluate_many([1])[0]

    assert row.evaluation_status == "configuration_error"
    assert row.reason_codes == ["ambiguous_monitoring_area"]
    assert row.monitoring_area_id is None
    assert row.zone_id is None
    assert row.base_score is None


# ============================================================================
# ambiguous zone priority tie
# ============================================================================


def test_ambiguous_zone_priority_tie():
    session = FakeSession()
    zone_a = _zone(1, AREA_ID, AREA_TYPE_ID, _ZONE_GEOJSON, priority=5)
    zone_b = _zone(2, AREA_ID, AREA_TYPE_ID, _ZONE_GEOJSON, priority=5)
    hotspot = _hotspot(1, longitude=_INSIDE_ZONE_POINT[0], latitude=_INSIDE_ZONE_POINT[1])
    service, *_ = _build_service(session, hotspots=[hotspot], zones=[zone_a, zone_b])

    row = service.evaluate_many([1])[0]

    assert row.evaluation_status == "configuration_error"
    # Reuses risk_rule_engine's own existing zone_priority_tie
    # configuration-error vocabulary -- never a second, competing name.
    assert row.reason_codes == ["zone_priority_tie"]
    assert row.monitoring_area_id == AREA_ID
    assert row.zone_id is None
    assert row.base_score is None


# ============================================================================
# heat-source / burn-permission context
# ============================================================================


def test_source_context_only():
    session = FakeSession()
    hotspot = _hotspot(1, longitude=_INSIDE_ZONE_POINT[0], latitude=_INSIDE_ZONE_POINT[1])
    service, *_ = _build_service(
        session, hotspots=[hotspot], heat_source_result=_source_context_heat_result(ZONE_ID)
    )

    row = service.evaluate_many([1])[0]

    assert row.evaluation_status == "scored"
    assert row.confirmed_normal_source_ids == [11]
    assert row.valid_permission_ids == []
    # base 40 + zone_adjustment 5 + permanent_source_adjustment -30 = 15
    assert row.final_score == 15
    assert row.risk_level == "low"


def test_valid_permission_only():
    session = FakeSession()
    hotspot = _hotspot(1, longitude=_INSIDE_ZONE_POINT[0], latitude=_INSIDE_ZONE_POINT[1])
    service, *_ = _build_service(
        session, hotspots=[hotspot], heat_source_result=_permission_context_heat_result(ZONE_ID)
    )

    row = service.evaluate_many([1])[0]

    assert row.confirmed_normal_source_ids == []
    assert row.valid_permission_ids == [21]
    # base 40 + zone_adjustment 5 + burn_permission_adjustment -20 = 25
    assert row.final_score == 25
    assert row.risk_level == "low"


def test_combined_source_and_permission():
    session = FakeSession()
    hotspot = _hotspot(1, longitude=_INSIDE_ZONE_POINT[0], latitude=_INSIDE_ZONE_POINT[1])
    service, *_ = _build_service(
        session, hotspots=[hotspot], heat_source_result=_combined_heat_result(ZONE_ID)
    )

    row = service.evaluate_many([1])[0]

    assert row.confirmed_normal_source_ids == [11]
    assert row.valid_permission_ids == [21]
    # base 40 + zone_adjustment 5 - 30 - 20 = -5 -> clamped to 0
    assert row.final_score == 0
    assert row.risk_level == "low"


def test_exact_contribution_and_reason_ordering():
    session = FakeSession()
    hotspot = _hotspot(1, longitude=_INSIDE_ZONE_POINT[0], latitude=_INSIDE_ZONE_POINT[1])
    service, *_ = _build_service(
        session, hotspots=[hotspot], heat_source_result=_combined_heat_result(ZONE_ID)
    )

    row = service.evaluate_many([1])[0]

    rule_codes = [c["rule_code"] for c in row.contributions]
    assert rule_codes == [
        "base_area_type",
        "monitoring_zone_adjustment",
        "permanent_heat_source_context",
        "valid_burn_permission_context",
        "score_clamp",
    ]
    assert row.reason_codes == [
        "base_area_type_score_applied",
        "monitoring_zone_adjustment_applied",
        "confirmed_normal_source_adjustment_applied",
        "valid_burn_permission_adjustment_applied",
        "score_clamped_to_minimum",
    ]
    assert sum(c["points"] for c in row.contributions) == row.final_score


# ============================================================================
# policy loading
# ============================================================================


def test_active_policy_loaded_exactly_once_for_multiple_hotspots():
    session = FakeSession()
    hotspots = [
        _hotspot(1, longitude=_INSIDE_ZONE_POINT[0], latitude=_INSIDE_ZONE_POINT[1]),
        _hotspot(2, longitude=_OUTSIDE_EVERYTHING_POINT[0], latitude=_OUTSIDE_EVERYTHING_POINT[1]),
        _hotspot(3, longitude=_INSIDE_AREA_OUTSIDE_ZONE_POINT[0], latitude=_INSIDE_AREA_OUTSIDE_ZONE_POINT[1]),
    ]
    service, policy_service, policy_repository, *_ = _build_service(session, hotspots=hotspots)

    results = service.evaluate_many([1, 2, 3])

    assert len(results) == 3
    assert policy_service.call_count == 1
    assert policy_repository.call_count == 1


def test_missing_active_policy_writes_zero_rows():
    session = FakeSession()
    hotspot = _hotspot(1, longitude=_INSIDE_ZONE_POINT[0], latitude=_INSIDE_ZONE_POINT[1])
    service, *_ = _build_service(session, hotspots=[hotspot], policy_record=None)

    with pytest.raises(MissingActiveRiskPolicyForEvaluationError):
        service.evaluate_many([1])

    assert session._evaluations == {}
    assert session.commit_count == 0


def test_invalid_active_policy_writes_zero_rows():
    session = FakeSession()
    hotspot = _hotspot(1, longitude=_INSIDE_ZONE_POINT[0], latitude=_INSIDE_ZONE_POINT[1])
    service, *_ = _build_service(
        session,
        hotspots=[hotspot],
        policy_error=MissingActiveRiskPolicyError("no active policy"),
    )

    with pytest.raises(MissingActiveRiskPolicyForEvaluationError):
        service.evaluate_many([1])

    assert session._evaluations == {}


def test_missing_active_policy_never_falls_back_to_phase3a_v1_hardcoded():
    # Even though POLICY (phase3a-v1) is available in this test module,
    # a missing active policy record must still abort the cycle -- never
    # silently substitute the hardcoded factory policy.
    session = FakeSession()
    hotspot = _hotspot(1, longitude=_INSIDE_ZONE_POINT[0], latitude=_INSIDE_ZONE_POINT[1])
    service, policy_service, *_ = _build_service(session, hotspots=[hotspot], policy_record=None)

    with pytest.raises(MissingActiveRiskPolicyForEvaluationError):
        service.evaluate_many([1])


def test_hotspot_not_found_raises():
    session = FakeSession()
    service, *_ = _build_service(session, hotspots=[])

    with pytest.raises(HotspotNotFoundForEvaluationError):
        service.evaluate_many([999])


# ============================================================================
# idempotency and concurrency
# ============================================================================


def test_identical_input_returns_existing_evaluation():
    session = FakeSession()
    hotspot = _hotspot(1, longitude=_INSIDE_ZONE_POINT[0], latitude=_INSIDE_ZONE_POINT[1])
    service, *_ = _build_service(session, hotspots=[hotspot])

    first = service.evaluate_many([1])[0]
    second = service.evaluate_many([1])[0]

    assert first.evaluation_id == second.evaluation_id
    assert len(session._evaluations) == 1


def test_changed_classification_input_creates_new_row():
    session = FakeSession()
    hotspot = _hotspot(1, longitude=_INSIDE_ZONE_POINT[0], latitude=_INSIDE_ZONE_POINT[1])
    service, *_ = _build_service(session, hotspots=[hotspot])
    first = service.evaluate_many([1])[0]

    # A changed zone risk_score_adjustment changes the resolved facts,
    # even though hotspot/policy/area/zone identity are all unchanged.
    changed_zone = _zone(ZONE_ID, AREA_ID, AREA_TYPE_ID, _ZONE_GEOJSON, risk_score_adjustment=9)
    service2, *_ = _build_service(session, hotspots=[hotspot], zones=[changed_zone])
    second = service2.evaluate_many([1])[0]

    assert first.evaluation_id != second.evaluation_id
    assert first.input_fingerprint != second.input_fingerprint
    assert len(session._evaluations) == 2


def test_changed_policy_creates_new_row():
    session = FakeSession()
    hotspot = _hotspot(1, longitude=_INSIDE_ZONE_POINT[0], latitude=_INSIDE_ZONE_POINT[1])
    service, *_ = _build_service(session, hotspots=[hotspot])
    first = service.evaluate_many([1])[0]

    other_policy_record = RiskScoringPolicyRecord(
        policy_id=2,
        policy_version="phase3a-v2",
        score_min=0,
        score_max=100,
        permanent_source_adjustment=-30,
        burn_permission_adjustment=-20,
        is_active=True,
    )
    service2, *_ = _build_service(
        session, hotspots=[hotspot], policy_record=other_policy_record
    )
    second = service2.evaluate_many([1])[0]

    assert first.evaluation_id != second.evaluation_id
    assert second.policy_id == 2
    assert len(session._evaluations) == 2


def test_concurrent_unique_race_recovers_and_returns_winner():
    session = FakeSession()
    session.force_integrity_error_on_next_flush = True
    hotspot = _hotspot(1, longitude=_INSIDE_ZONE_POINT[0], latitude=_INSIDE_ZONE_POINT[1])
    service, *_ = _build_service(session, hotspots=[hotspot])

    row = service.evaluate_many([1])[0]

    assert row.evaluation_id == 9999
    assert session.commit_count == 1
    assert session.rollback_count == 0


def test_concurrent_unique_race_recovers_from_deadlock_shaped_failure():
    # Not every concurrent-insert race on the same unique identity
    # surfaces as a clean duplicate-key IntegrityError -- InnoDB may
    # instead resolve it as a deadlock (OperationalError) when neither
    # competing row already exists at read time (see the Phase 3B1
    # concurrency validation report for the identical MySQL behavior on
    # risk_scoring_policy.active_policy_slot). The loser must still
    # recover and return the winner, not raise.
    session = FakeSession()
    session.force_deadlock_on_next_flush = True
    hotspot = _hotspot(1, longitude=_INSIDE_ZONE_POINT[0], latitude=_INSIDE_ZONE_POINT[1])
    service, *_ = _build_service(session, hotspots=[hotspot])

    row = service.evaluate_many([1])[0]

    assert row.evaluation_id == 8888
    assert session.commit_count == 1


def test_append_only_no_update_or_delete_ever_called():
    source = Path(__file__).resolve().parent.parent.joinpath(
        "app", "services", "hotspot_risk_evaluation_service.py"
    ).read_text(encoding="utf-8")
    assert "_evaluations.update(" not in source
    assert "_evaluations.delete(" not in source
    assert ".apply_changes(" not in source


# ============================================================================
# satellite_hotspot immutability
# ============================================================================


def test_satellite_hotspot_row_is_never_mutated():
    session = FakeSession()
    hotspot = _hotspot(1, longitude=_INSIDE_ZONE_POINT[0], latitude=_INSIDE_ZONE_POINT[1])
    before = dict(hotspot.__dict__)
    service, *_ = _build_service(session, hotspots=[hotspot])

    service.evaluate_many([1])

    after = dict(hotspot.__dict__)
    assert before == after


def test_service_source_never_writes_to_satellite_hotspot():
    source = Path(__file__).resolve().parent.parent.joinpath(
        "app", "services", "hotspot_risk_evaluation_service.py"
    ).read_text(encoding="utf-8")
    assert "hotspot.monitoring_area_id =" not in source
    assert "hotspot.is_within_monitoring_scope =" not in source
    assert "setattr(hotspot" not in source


# ============================================================================
# sanitized persistence errors
# ============================================================================


def test_unexpected_persistence_failure_rolls_back_and_sanitizes():
    session = FakeSession()
    session.force_error_on_next_flush = OperationalError(
        "INSERT INTO hotspot_risk_evaluation ...",
        {},
        Exception("connection lost host=10.0.0.5 user=firewatch_app"),
    )
    hotspot = _hotspot(1, longitude=_INSIDE_ZONE_POINT[0], latitude=_INSIDE_ZONE_POINT[1])
    service, *_ = _build_service(session, hotspots=[hotspot])

    with pytest.raises(HotspotRiskEvaluationPersistenceError) as exc_info:
        service.evaluate_many([1])

    message = str(exc_info.value)
    assert "10.0.0.5" not in message
    assert "firewatch_app" not in message
    assert "INSERT INTO" not in message
    assert session.rollback_count == 1
    assert session.commit_count == 0


# ============================================================================
# scope: no API/worker/alert/notification/frontend/FIRMS/GUTS-ESS code
# ============================================================================


def test_service_module_has_no_forbidden_integration_surface():
    # Scoped to actual import lines, not prose -- the module's own
    # docstring legitimately explains what it does NOT do ("no API
    # endpoint, worker, scheduler, alert, or notification code"), which
    # a bare substring scan would misfire on.
    source = Path(__file__).resolve().parent.parent.joinpath(
        "app", "services", "hotspot_risk_evaluation_service.py"
    ).read_text(encoding="utf-8")
    import_lines = [
        line
        for line in source.splitlines()
        if line.startswith("from app.") or line.startswith("import app.")
    ]
    forbidden_module_substrings = (
        "app.api",
        "app.routers",
        "app.workers",
        "app.integrations.firms",
        "app.services.audit_service",
    )
    for line in import_lines:
        for token in forbidden_module_substrings:
            assert token not in line
    assert "fastapi" not in source.lower()
    assert "APIRouter" not in source


# ============================================================================
# repository injection is flush-only (service never commits/rolls back
# via the repository -- only via self._db directly)
# ============================================================================


def test_evaluation_repository_used_by_service_is_flush_only():
    source = Path(__file__).resolve().parent.parent.joinpath(
        "app", "repositories", "hotspot_risk_evaluation_repository.py"
    ).read_text(encoding="utf-8")
    assert "commit(" not in source
    assert "rollback(" not in source


# ============================================================================
# policy_snapshot -- Phase 3B3's smallest-additive change so a cycle
# orchestrator can load the active policy exactly once per claimed
# cycle and reuse it across every evaluate_many() call in that cycle.
# ============================================================================


def test_load_active_policy_snapshot_returns_record_and_policy():
    session = FakeSession()
    service, policy_service, policy_repository, *_ = _build_service(session, hotspots=[])

    policy_record, policy = service.load_active_policy_snapshot()

    assert policy_record is POLICY_RECORD
    assert policy is POLICY
    assert policy_service.call_count == 1
    assert policy_repository.call_count == 1


def test_load_active_policy_snapshot_raises_on_missing_active_policy():
    session = FakeSession()
    service, *_ = _build_service(session, hotspots=[], policy_record=None)

    with pytest.raises(MissingActiveRiskPolicyForEvaluationError):
        service.load_active_policy_snapshot()


def test_evaluate_many_with_supplied_snapshot_never_loads_its_own_policy():
    session = FakeSession()
    hotspot = _hotspot(1, longitude=_INSIDE_ZONE_POINT[0], latitude=_INSIDE_ZONE_POINT[1])
    service, policy_service, policy_repository, *_ = _build_service(session, hotspots=[hotspot])
    snapshot = (POLICY_RECORD, POLICY)

    results = service.evaluate_many([1], policy_snapshot=snapshot)

    assert len(results) == 1
    assert results[0].evaluation_status == "scored"
    # The internal loader was never called at all -- the supplied
    # snapshot was used as-is.
    assert policy_service.call_count == 0
    assert policy_repository.call_count == 0


def test_evaluate_many_omitted_snapshot_preserves_original_phase3b2_behavior():
    # Default (no policy_snapshot argument) is byte-identical to Phase
    # 3B2's original behavior: loads its own snapshot internally, once
    # per call.
    session = FakeSession()
    hotspot = _hotspot(1, longitude=_INSIDE_ZONE_POINT[0], latitude=_INSIDE_ZONE_POINT[1])
    service, policy_service, policy_repository, *_ = _build_service(session, hotspots=[hotspot])

    results = service.evaluate_many([1])

    assert len(results) == 1
    assert policy_service.call_count == 1
    assert policy_repository.call_count == 1


def test_one_snapshot_reused_across_many_separate_evaluate_many_calls():
    # Simulates a Phase 3B3 cycle orchestrator's own per-hotspot loop:
    # load_active_policy_snapshot() once, then reuse that exact snapshot
    # across several separate evaluate_many([single_id], ...) calls --
    # the policy is still only ever loaded once for the whole cycle.
    session = FakeSession()
    hotspots = [
        _hotspot(1, longitude=_INSIDE_ZONE_POINT[0], latitude=_INSIDE_ZONE_POINT[1]),
        _hotspot(2, longitude=_OUTSIDE_EVERYTHING_POINT[0], latitude=_OUTSIDE_EVERYTHING_POINT[1]),
        _hotspot(3, longitude=_INSIDE_AREA_OUTSIDE_ZONE_POINT[0], latitude=_INSIDE_AREA_OUTSIDE_ZONE_POINT[1]),
    ]
    service, policy_service, policy_repository, *_ = _build_service(session, hotspots=hotspots)

    snapshot = service.load_active_policy_snapshot()
    assert policy_service.call_count == 1

    for hotspot_id in (1, 2, 3):
        service.evaluate_many([hotspot_id], policy_snapshot=snapshot)

    assert policy_service.call_count == 1
    assert policy_repository.call_count == 1
