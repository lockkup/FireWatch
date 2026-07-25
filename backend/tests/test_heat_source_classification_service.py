import inspect
import math
from datetime import datetime, time, timezone

import pytest

from app.models.burn_permission import BurnPermission
from app.models.permanent_heat_source import PermanentHeatSource
from app.services import heat_source_classification_service as classifier_module
from app.services.heat_source_classification_service import (
    FRP_STATUS_INSIDE,
    FRP_STATUS_INVALID_CONFIGURATION,
    FRP_STATUS_NOT_CONFIGURED,
    FRP_STATUS_OUTSIDE,
    FRP_STATUS_UNAVAILABLE,
    HeatSourceClassificationResult,
    HeatSourceClassificationService,
    HeatSourceEvaluation,
    InvalidCoordinateError,
    InvalidDetectedAtError,
    InvalidFrpError,
    InvalidZoneIdError,
    REASON_INVALID_FOOTPRINT_CONFIGURATION,
    REASON_INVALID_FRP_CONFIGURATION,
    REASON_INVALID_TIME_CONFIGURATION,
    TIME_STATUS_INSIDE,
    TIME_STATUS_INVALID_CONFIGURATION,
    TIME_STATUS_NOT_CONFIGURED,
    TIME_STATUS_OUTSIDE,
)
from app.utils.distance_utils import meters_to_degrees_longitude

# ---- Fictional in-memory fixtures only. No database, Docker, network, or
# filesystem access anywhere in this file -- PermanentHeatSource/
# BurnPermission are plain, never-flushed ORM objects (same convention as
# tests/test_zone_classification_service.py), and both fake repositories
# below simply return a preset list, exactly mirroring what the already
# separately-tested real repositories would filter down to.


def _source(**overrides) -> PermanentHeatSource:
    defaults = dict(
        source_id=1,
        zone_id=1,
        source_name="Fictional Factory",
        source_type="factory",
        latitude=19.0,
        longitude=100.0,
        radius_meter=500.0,
        normal_start_time=None,
        normal_end_time=None,
        normal_frp_min=None,
        normal_frp_max=None,
        is_active=True,
    )
    defaults.update(overrides)
    return PermanentHeatSource(**defaults)


def _permit(**overrides) -> BurnPermission:
    defaults = dict(
        permission_id=1,
        zone_id=1,
        approval_reference="FICTIONAL-REF-0001",
        permission_type="agricultural",
        start_datetime=datetime(2026, 1, 1, 0, 0, 0),
        end_datetime=datetime(2026, 12, 31, 0, 0, 0),
        responsible_name="Fictional Responsible Person",
        permission_status="approved",
    )
    defaults.update(overrides)
    return BurnPermission(**defaults)


class FakePermanentHeatSourceRepository:
    def __init__(self, sources: list[PermanentHeatSource]) -> None:
        self._sources = sources
        self.calls: list[int] = []

    def list_active_by_zone(self, zone_id):
        self.calls.append(zone_id)
        return list(self._sources)


class FakeBurnPermissionRepository:
    def __init__(self, permits: list[BurnPermission]) -> None:
        self._permits = permits
        self.calls: list[tuple] = []

    def list_valid_for_zone_at(self, zone_id, detected_at_utc):
        self.calls.append((zone_id, detected_at_utc))
        return list(self._permits)


def _make_service(*, sources=None, permits=None):
    source_repo = FakePermanentHeatSourceRepository(sources or [])
    permit_repo = FakeBurnPermissionRepository(permits or [])
    service = HeatSourceClassificationService(
        permanent_heat_source_repository=source_repo,
        burn_permission_repository=permit_repo,
    )
    return service, source_repo, permit_repo


_DETECTED_AT = datetime(2026, 6, 1, 12, 0, 0)


# ---- 1. no context ----------------------------------------------------------


def test_no_active_source_and_no_permit():
    service, _, _ = _make_service(sources=[], permits=[])

    result = service.classify(zone_id=1, latitude=19.0, longitude=100.0, detected_at_utc=_DETECTED_AT)

    assert result.source_evaluations == ()
    assert result.footprint_match_source_ids == ()
    assert result.confirmed_normal_source_ids == ()
    assert result.valid_permission_ids == ()
    assert result.has_permanent_source_context is False
    assert result.has_valid_burn_permission is False
    assert result.requires_full_evaluation is True


# ---- 2/3. spatial matching --------------------------------------------------


def test_point_outside_every_source_footprint():
    source = _source(latitude=19.0, longitude=100.0, radius_meter=100.0)
    service, _, _ = _make_service(sources=[source])

    # Far enough away (~1 degree) to be well outside a 100m radius.
    result = service.classify(zone_id=1, latitude=20.0, longitude=101.0, detected_at_utc=_DETECTED_AT)

    assert result.source_evaluations[0].within_footprint is False
    assert result.footprint_match_source_ids == ()
    assert result.confirmed_normal_source_ids == ()


def test_point_at_circle_boundary_is_inside():
    source = _source(latitude=19.0, longitude=100.0, radius_meter=500.0)
    service, _, _ = _make_service(sources=[source])

    # Exact vertex (angle 0) of the same 64-gon approximation the service
    # itself builds -- guaranteed to lie exactly on the polygon boundary.
    boundary_longitude = 100.0 + meters_to_degrees_longitude(500.0, 19.0)

    result = service.classify(
        zone_id=1, latitude=19.0, longitude=boundary_longitude, detected_at_utc=_DETECTED_AT
    )

    assert result.source_evaluations[0].within_footprint is True


def test_point_just_outside_circle_boundary_is_excluded():
    source = _source(latitude=19.0, longitude=100.0, radius_meter=500.0)
    service, _, _ = _make_service(sources=[source])

    # Same vertex used by the boundary-inclusive test above, pushed
    # slightly further out along the same axis -- must now be excluded.
    just_outside_longitude = 100.0 + meters_to_degrees_longitude(510.0, 19.0)

    result = service.classify(
        zone_id=1, latitude=19.0, longitude=just_outside_longitude, detected_at_utc=_DETECTED_AT
    )

    assert result.source_evaluations[0].within_footprint is False


# ---- 4. no time/FRP configuration ------------------------------------------


def test_point_inside_source_with_no_time_or_frp_configuration():
    source = _source(latitude=19.0, longitude=100.0, radius_meter=500.0)
    service, _, _ = _make_service(sources=[source])

    result = service.classify(zone_id=1, latitude=19.0, longitude=100.0, detected_at_utc=_DETECTED_AT)

    evaluation = result.source_evaluations[0]
    assert evaluation.within_footprint is True
    assert evaluation.time_status == TIME_STATUS_NOT_CONFIGURED
    assert evaluation.frp_status == FRP_STATUS_NOT_CONFIGURED
    assert evaluation.is_confirmed_normal_match is True
    assert result.confirmed_normal_source_ids == (source.source_id,)


# ---- malformed source data defensive handling -------------------------------
#
# The permanent_heat_source CHECK constraints (radius_meter > 0,
# ck_permanent_heat_source_normal_time_paired,
# ck_permanent_heat_source_normal_frp_paired) already prevent these
# states for real persisted rows -- these tests prove a malformed
# in-memory record (e.g. from a bug elsewhere, or a future caller that
# doesn't go through the repository) cannot crash evaluation of the
# whole hotspot, AND cannot be silently treated as the neutral
# "not_configured" state -- which does not block is_confirmed_normal_match
# and would let a malformed source be wrongly reported as confirmed.
# Unpaired time/FRP fields and unusable footprint data instead map to
# their own "invalid_configuration" categorical state, which always
# blocks confirmation.


def test_unpaired_normal_time_fields_produce_invalid_configuration_not_not_configured():
    for kwargs in (
        dict(normal_start_time=time(6, 0), normal_end_time=None),
        dict(normal_start_time=None, normal_end_time=time(18, 0)),
    ):
        source = _source(latitude=19.0, longitude=100.0, radius_meter=500.0, **kwargs)
        service, _, _ = _make_service(sources=[source])

        result = service.classify(zone_id=1, latitude=19.0, longitude=100.0, detected_at_utc=_DETECTED_AT)

        evaluation = result.source_evaluations[0]
        assert evaluation.time_status == TIME_STATUS_INVALID_CONFIGURATION
        assert evaluation.time_status != TIME_STATUS_NOT_CONFIGURED
        assert REASON_INVALID_TIME_CONFIGURATION in evaluation.reason_codes


def test_unpaired_normal_frp_fields_produce_invalid_configuration_not_not_configured():
    for kwargs in (
        dict(normal_frp_min=10.0, normal_frp_max=None),
        dict(normal_frp_min=None, normal_frp_max=50.0),
    ):
        source = _source(latitude=19.0, longitude=100.0, radius_meter=500.0, **kwargs)
        service, _, _ = _make_service(sources=[source])

        result = service.classify(
            zone_id=1, latitude=19.0, longitude=100.0, detected_at_utc=_DETECTED_AT, frp=15.0
        )

        evaluation = result.source_evaluations[0]
        assert evaluation.frp_status == FRP_STATUS_INVALID_CONFIGURATION
        assert evaluation.frp_status != FRP_STATUS_NOT_CONFIGURED
        assert REASON_INVALID_FRP_CONFIGURATION in evaluation.reason_codes


def test_unpaired_time_or_frp_configuration_forces_is_confirmed_normal_match_false():
    unpaired_time_source = _source(
        source_id=1, latitude=19.0, longitude=100.0, radius_meter=500.0,
        normal_start_time=time(6, 0), normal_end_time=None,
    )
    unpaired_frp_source = _source(
        source_id=2, latitude=19.0, longitude=100.0, radius_meter=500.0,
        normal_frp_min=10.0, normal_frp_max=None,
    )
    service, _, _ = _make_service(sources=[unpaired_time_source, unpaired_frp_source])

    result = service.classify(
        zone_id=1, latitude=19.0, longitude=100.0, detected_at_utc=_DETECTED_AT, frp=15.0
    )

    assert result.source_evaluations[0].is_confirmed_normal_match is False
    assert result.source_evaluations[1].is_confirmed_normal_match is False
    assert result.confirmed_normal_source_ids == ()


def test_both_null_time_and_frp_remain_the_legitimate_neutral_not_configured_state():
    # Regression guard: the fix above must not disturb the genuinely
    # neutral both-NULL case, which is still a normal, approved,
    # non-blocking "unknown" state.
    source = _source(latitude=19.0, longitude=100.0, radius_meter=500.0)
    service, _, _ = _make_service(sources=[source])

    result = service.classify(zone_id=1, latitude=19.0, longitude=100.0, detected_at_utc=_DETECTED_AT)

    evaluation = result.source_evaluations[0]
    assert evaluation.time_status == TIME_STATUS_NOT_CONFIGURED
    assert evaluation.frp_status == FRP_STATUS_NOT_CONFIGURED
    assert evaluation.is_confirmed_normal_match is True
    assert REASON_INVALID_TIME_CONFIGURATION not in evaluation.reason_codes
    assert REASON_INVALID_FRP_CONFIGURATION not in evaluation.reason_codes


def test_zero_radius_source_is_excluded_not_crashed():
    source = _source(radius_meter=0.0)
    service, _, _ = _make_service(sources=[source])

    result = service.classify(zone_id=1, latitude=19.0, longitude=100.0, detected_at_utc=_DETECTED_AT)

    evaluation = result.source_evaluations[0]
    assert evaluation.within_footprint is False
    assert evaluation.is_confirmed_normal_match is False
    assert REASON_INVALID_FOOTPRINT_CONFIGURATION in evaluation.reason_codes


def test_negative_radius_source_is_excluded_not_crashed():
    source = _source(radius_meter=-50.0)
    service, _, _ = _make_service(sources=[source])

    result = service.classify(zone_id=1, latitude=19.0, longitude=100.0, detected_at_utc=_DETECTED_AT)

    assert result.source_evaluations[0].within_footprint is False


@pytest.mark.parametrize(
    "malformed_kwargs",
    [
        dict(radius_meter=None),
        dict(radius_meter=True),
        dict(radius_meter="not-a-number"),
        dict(radius_meter=float("nan")),
        dict(radius_meter=float("inf")),
        dict(latitude=None),
        dict(latitude=float("nan")),
        dict(latitude=200.0),  # outside -90..90, rejected deep inside the metric-circle utility
        dict(longitude=float("inf")),
    ],
)
def test_malformed_footprint_configuration_never_crashes_and_is_excluded(malformed_kwargs):
    base_kwargs = dict(latitude=19.0, longitude=100.0, radius_meter=500.0)
    base_kwargs.update(malformed_kwargs)
    source = _source(**base_kwargs)
    service, _, _ = _make_service(sources=[source])

    result = service.classify(zone_id=1, latitude=19.0, longitude=100.0, detected_at_utc=_DETECTED_AT)

    evaluation = result.source_evaluations[0]
    assert evaluation.within_footprint is False
    assert evaluation.is_confirmed_normal_match is False
    assert REASON_INVALID_FOOTPRINT_CONFIGURATION in evaluation.reason_codes


def test_malformed_source_remains_present_in_source_evaluations():
    malformed = _source(source_id=1, radius_meter=0.0)
    service, _, _ = _make_service(sources=[malformed])

    result = service.classify(zone_id=1, latitude=19.0, longitude=100.0, detected_at_utc=_DETECTED_AT)

    assert len(result.source_evaluations) == 1
    assert result.source_evaluations[0].source_id == 1
    assert result.requires_full_evaluation is True


def test_malformed_source_does_not_prevent_another_source_from_being_confirmed():
    malformed = _source(source_id=1, radius_meter=0.0)
    valid = _source(source_id=2, latitude=19.0, longitude=100.0, radius_meter=500.0)
    service, _, _ = _make_service(sources=[malformed, valid])

    result = service.classify(zone_id=1, latitude=19.0, longitude=100.0, detected_at_utc=_DETECTED_AT)

    assert [e.source_id for e in result.source_evaluations] == [1, 2]
    assert result.source_evaluations[0].is_confirmed_normal_match is False
    assert result.source_evaluations[1].is_confirmed_normal_match is True
    assert result.confirmed_normal_source_ids == (2,)
    assert result.requires_full_evaluation is True


def test_no_raw_malformed_value_appears_in_reason_codes():
    source = _source(
        latitude=19.0, longitude=100.0, radius_meter="not-a-number",
        normal_frp_min=999999.0, normal_frp_max=None,
    )
    service, _, _ = _make_service(sources=[source])

    result = service.classify(
        zone_id=1, latitude=19.0, longitude=100.0, detected_at_utc=_DETECTED_AT, frp=5.0
    )

    for code in result.source_evaluations[0].reason_codes:
        assert "not-a-number" not in code
        assert "999999" not in code
        # Every reason code is a plain safe categorical string.
        assert code.replace("_", "").isalpha()


# ---- 5-8. daytime window ----------------------------------------------------


def _time_service(*, normal_start_time, normal_end_time, detected_time):
    source = _source(
        latitude=19.0, longitude=100.0, radius_meter=500.0,
        normal_start_time=normal_start_time, normal_end_time=normal_end_time,
    )
    service, _, _ = _make_service(sources=[source])
    detected_at_utc = datetime.combine(datetime(2026, 6, 1).date(), detected_time)
    return service.classify(zone_id=1, latitude=19.0, longitude=100.0, detected_at_utc=detected_at_utc)


def test_normal_daytime_window_inside():
    result = _time_service(normal_start_time=time(6, 0), normal_end_time=time(18, 0), detected_time=time(12, 0))
    assert result.source_evaluations[0].time_status == TIME_STATUS_INSIDE


def test_normal_daytime_window_outside():
    result = _time_service(normal_start_time=time(6, 0), normal_end_time=time(18, 0), detected_time=time(20, 0))
    assert result.source_evaluations[0].time_status == TIME_STATUS_OUTSIDE


def test_daytime_start_boundary_inclusive():
    result = _time_service(normal_start_time=time(6, 0), normal_end_time=time(18, 0), detected_time=time(6, 0))
    assert result.source_evaluations[0].time_status == TIME_STATUS_INSIDE


def test_daytime_end_boundary_inclusive():
    result = _time_service(normal_start_time=time(6, 0), normal_end_time=time(18, 0), detected_time=time(18, 0))
    assert result.source_evaluations[0].time_status == TIME_STATUS_INSIDE


# ---- 9-12. overnight window --------------------------------------------------


def test_overnight_window_before_midnight():
    result = _time_service(normal_start_time=time(22, 0), normal_end_time=time(4, 0), detected_time=time(23, 0))
    assert result.source_evaluations[0].time_status == TIME_STATUS_INSIDE


def test_overnight_window_after_midnight():
    result = _time_service(normal_start_time=time(22, 0), normal_end_time=time(4, 0), detected_time=time(2, 0))
    assert result.source_evaluations[0].time_status == TIME_STATUS_INSIDE


def test_overnight_start_boundary_inclusive():
    result = _time_service(normal_start_time=time(22, 0), normal_end_time=time(4, 0), detected_time=time(22, 0))
    assert result.source_evaluations[0].time_status == TIME_STATUS_INSIDE


def test_overnight_end_boundary_inclusive():
    result = _time_service(normal_start_time=time(22, 0), normal_end_time=time(4, 0), detected_time=time(4, 0))
    assert result.source_evaluations[0].time_status == TIME_STATUS_INSIDE


def test_overnight_window_handles_midnight_correctly():
    # start > end (22:00 > 00:00) so this takes the overnight branch.
    # Exactly midnight is the inclusive end boundary; one second past
    # midnight must fall outside (too late for "yesterday", too early
    # for 22:00 tonight).
    at_midnight = _time_service(
        normal_start_time=time(22, 0), normal_end_time=time(0, 0), detected_time=time(0, 0)
    )
    assert at_midnight.source_evaluations[0].time_status == TIME_STATUS_INSIDE

    just_after_midnight = _time_service(
        normal_start_time=time(22, 0), normal_end_time=time(0, 0), detected_time=time(0, 0, 1)
    )
    assert just_after_midnight.source_evaluations[0].time_status == TIME_STATUS_OUTSIDE


def test_start_equals_end_is_a_single_inclusive_instant():
    # Documented current behavior: start == end takes the non-overnight
    # branch (start <= end is True), so exactly that one instant is
    # inside and every other instant -- including one microsecond away
    # -- is outside. This is a zero-duration window, not "always inside"
    # or "always outside".
    exact_instant = _time_service(
        normal_start_time=time(12, 0, 0), normal_end_time=time(12, 0, 0), detected_time=time(12, 0, 0)
    )
    assert exact_instant.source_evaluations[0].time_status == TIME_STATUS_INSIDE

    one_microsecond_later = _time_service(
        normal_start_time=time(12, 0, 0), normal_end_time=time(12, 0, 0), detected_time=time(12, 0, 0, 1)
    )
    assert one_microsecond_later.source_evaluations[0].time_status == TIME_STATUS_OUTSIDE


def test_microseconds_do_not_produce_accidental_boundary_error():
    just_before_start = _time_service(
        normal_start_time=time(6, 0, 0), normal_end_time=time(18, 0, 0), detected_time=time(5, 59, 59, 999999)
    )
    assert just_before_start.source_evaluations[0].time_status == TIME_STATUS_OUTSIDE

    just_after_end = _time_service(
        normal_start_time=time(6, 0, 0), normal_end_time=time(18, 0, 0), detected_time=time(18, 0, 0, 1)
    )
    assert just_after_end.source_evaluations[0].time_status == TIME_STATUS_OUTSIDE


# ---- 13-17. FRP evaluation ---------------------------------------------------


def _frp_service(*, frp_min, frp_max, hotspot_frp):
    source = _source(
        latitude=19.0, longitude=100.0, radius_meter=500.0,
        normal_frp_min=frp_min, normal_frp_max=frp_max,
    )
    service, _, _ = _make_service(sources=[source])
    return service.classify(
        zone_id=1, latitude=19.0, longitude=100.0, detected_at_utc=_DETECTED_AT, frp=hotspot_frp
    )


def test_frp_lower_boundary_inclusive():
    result = _frp_service(frp_min=10.0, frp_max=50.0, hotspot_frp=10.0)
    assert result.source_evaluations[0].frp_status == FRP_STATUS_INSIDE


def test_frp_upper_boundary_inclusive():
    result = _frp_service(frp_min=10.0, frp_max=50.0, hotspot_frp=50.0)
    assert result.source_evaluations[0].frp_status == FRP_STATUS_INSIDE


def test_frp_below_range():
    result = _frp_service(frp_min=10.0, frp_max=50.0, hotspot_frp=9.0)
    evaluation = result.source_evaluations[0]
    assert evaluation.frp_status == FRP_STATUS_OUTSIDE
    assert evaluation.is_confirmed_normal_match is False


def test_frp_above_range():
    result = _frp_service(frp_min=10.0, frp_max=50.0, hotspot_frp=51.0)
    evaluation = result.source_evaluations[0]
    assert evaluation.frp_status == FRP_STATUS_OUTSIDE
    assert evaluation.is_confirmed_normal_match is False


def test_configured_frp_range_with_missing_hotspot_frp():
    result = _frp_service(frp_min=10.0, frp_max=50.0, hotspot_frp=None)
    evaluation = result.source_evaluations[0]
    assert evaluation.frp_status == FRP_STATUS_UNAVAILABLE
    assert evaluation.is_confirmed_normal_match is False


# ---- 18-21. burn permission evaluation --------------------------------------


def test_valid_approved_burn_permission_returned():
    permit = _permit(permission_id=7, permission_status="approved")
    service, _, _ = _make_service(permits=[permit])

    result = service.classify(zone_id=1, latitude=19.0, longitude=100.0, detected_at_utc=_DETECTED_AT)

    assert result.valid_permission_ids == (7,)
    assert result.has_valid_burn_permission is True


def test_future_permission_excluded_by_repository_result():
    # The repository is solely responsible for the future/expired/status
    # filtering (already exhaustively covered in
    # tests/test_burn_permission_repository.py) -- here the fake simply
    # returns what the real repository would for a future-only permit:
    # nothing.
    service, _, _ = _make_service(permits=[])

    result = service.classify(zone_id=1, latitude=19.0, longitude=100.0, detected_at_utc=_DETECTED_AT)

    assert result.valid_permission_ids == ()
    assert result.has_valid_burn_permission is False


def test_expired_permission_excluded_by_repository_result():
    service, _, _ = _make_service(permits=[])

    result = service.classify(zone_id=1, latitude=19.0, longitude=100.0, detected_at_utc=_DETECTED_AT)

    assert result.valid_permission_ids == ()
    assert result.has_valid_burn_permission is False


def test_pending_revoked_cancelled_permission_excluded_by_repository_result():
    service, _, _ = _make_service(permits=[])

    result = service.classify(zone_id=1, latitude=19.0, longitude=100.0, detected_at_utc=_DETECTED_AT)

    assert result.valid_permission_ids == ()
    assert result.has_valid_burn_permission is False


# ---- 22-24. multiple matches / combined context ------------------------------


def test_multiple_overlapping_sources_all_reported_in_deterministic_order():
    first = _source(source_id=1, latitude=19.0, longitude=100.0, radius_meter=500.0)
    second = _source(source_id=2, latitude=19.001, longitude=100.001, radius_meter=500.0)
    service, _, _ = _make_service(sources=[first, second])

    result = service.classify(zone_id=1, latitude=19.0, longitude=100.0, detected_at_utc=_DETECTED_AT)

    assert [e.source_id for e in result.source_evaluations] == [1, 2]
    assert result.footprint_match_source_ids == (1, 2)


def test_multiple_overlapping_valid_permits_all_reported():
    first = _permit(permission_id=1, approval_reference="A")
    second = _permit(permission_id=2, approval_reference="B")
    service, _, _ = _make_service(permits=[first, second])

    result = service.classify(zone_id=1, latitude=19.0, longitude=100.0, detected_at_utc=_DETECTED_AT)

    assert result.valid_permission_ids == (1, 2)


def test_source_and_permit_both_match_simultaneously():
    source = _source(source_id=1, latitude=19.0, longitude=100.0, radius_meter=500.0)
    permit = _permit(permission_id=1)
    service, _, _ = _make_service(sources=[source], permits=[permit])

    result = service.classify(zone_id=1, latitude=19.0, longitude=100.0, detected_at_utc=_DETECTED_AT)

    assert result.has_permanent_source_context is True
    assert result.has_valid_burn_permission is True
    assert result.confirmed_normal_source_ids == (1,)
    assert result.valid_permission_ids == (1,)
    assert result.requires_full_evaluation is True


# ---- 25. inactive source excluded by repository result -----------------------


def test_inactive_source_excluded_by_repository_result():
    # list_active_by_zone() already filters is_active=False (see
    # tests/test_permanent_heat_source_repository.py) -- the fake mirrors
    # that by simply never including the inactive row.
    service, _, _ = _make_service(sources=[])

    result = service.classify(zone_id=1, latitude=19.0, longitude=100.0, detected_at_utc=_DETECTED_AT)

    assert result.footprint_match_source_ids == ()
    assert result.has_permanent_source_context is False


# ---- 26-28. input validation --------------------------------------------------


def test_latitude_longitude_validation():
    service, _, _ = _make_service()

    with pytest.raises(InvalidCoordinateError):
        service.classify(zone_id=1, latitude=91.0, longitude=100.0, detected_at_utc=_DETECTED_AT)

    with pytest.raises(InvalidCoordinateError):
        service.classify(zone_id=1, latitude=19.0, longitude=181.0, detected_at_utc=_DETECTED_AT)


def test_non_finite_coordinate_and_frp_validation():
    service, _, _ = _make_service()

    with pytest.raises(InvalidCoordinateError):
        service.classify(zone_id=1, latitude=float("nan"), longitude=100.0, detected_at_utc=_DETECTED_AT)

    with pytest.raises(InvalidCoordinateError):
        service.classify(zone_id=1, latitude=19.0, longitude=float("inf"), detected_at_utc=_DETECTED_AT)

    with pytest.raises(InvalidFrpError):
        service.classify(
            zone_id=1, latitude=19.0, longitude=100.0, detected_at_utc=_DETECTED_AT, frp=float("nan")
        )


def test_negative_frp_rejected():
    service, _, _ = _make_service()

    with pytest.raises(InvalidFrpError):
        service.classify(zone_id=1, latitude=19.0, longitude=100.0, detected_at_utc=_DETECTED_AT, frp=-1.0)


def test_infinite_frp_rejected():
    service, _, _ = _make_service()

    with pytest.raises(InvalidFrpError):
        service.classify(
            zone_id=1, latitude=19.0, longitude=100.0, detected_at_utc=_DETECTED_AT, frp=float("inf")
        )


def test_invalid_zone_id_rejected():
    service, _, _ = _make_service()

    for bad_zone_id in (0, -1, "1"):
        with pytest.raises(InvalidZoneIdError):
            service.classify(
                zone_id=bad_zone_id, latitude=19.0, longitude=100.0, detected_at_utc=_DETECTED_AT
            )


def test_bool_not_accidentally_accepted_as_zone_id():
    # bool is a subclass of int in Python -- isinstance(True, int) is
    # True -- so this must be checked explicitly, not just `isinstance(x, int)`.
    service, _, _ = _make_service()

    for bad_zone_id in (True, False):
        with pytest.raises(InvalidZoneIdError):
            service.classify(
                zone_id=bad_zone_id, latitude=19.0, longitude=100.0, detected_at_utc=_DETECTED_AT
            )


def test_bool_not_accidentally_accepted_as_frp():
    service, _, _ = _make_service()

    for bad_frp in (True, False):
        with pytest.raises(InvalidFrpError):
            service.classify(
                zone_id=1, latitude=19.0, longitude=100.0, detected_at_utc=_DETECTED_AT, frp=bad_frp
            )


def test_timezone_aware_detected_at_utc_rejected():
    service, _, _ = _make_service()

    with pytest.raises(InvalidDetectedAtError):
        service.classify(
            zone_id=1,
            latitude=19.0,
            longitude=100.0,
            detected_at_utc=datetime(2026, 6, 1, 12, 0, 0, tzinfo=timezone.utc),
        )


def test_non_datetime_detected_at_utc_rejected():
    service, _, _ = _make_service()

    for bad_value in ("2026-06-01T12:00:00", None, 20260601):
        with pytest.raises(InvalidDetectedAtError):
            service.classify(zone_id=1, latitude=19.0, longitude=100.0, detected_at_utc=bad_value)


# ---- 29. repository call inputs -----------------------------------------------


def test_repository_methods_called_with_exact_zone_and_time_inputs():
    service, source_repo, permit_repo = _make_service()

    service.classify(zone_id=42, latitude=19.0, longitude=100.0, detected_at_utc=_DETECTED_AT)

    assert source_repo.calls == [42]
    assert permit_repo.calls == [(42, _DETECTED_AT)]


def test_repositories_are_each_called_exactly_once_per_classification():
    source = _source()
    permit = _permit()
    service, source_repo, permit_repo = _make_service(sources=[source], permits=[permit])

    service.classify(zone_id=1, latitude=19.0, longitude=100.0, detected_at_utc=_DETECTED_AT)

    assert len(source_repo.calls) == 1
    assert len(permit_repo.calls) == 1


# ---- 30-32. no persistence / mutation / satellite_hotspot -------------------


def test_service_never_owns_a_transaction_or_persists_anything():
    source_text = inspect.getsource(classifier_module)
    for forbidden in (".commit(", ".rollback(", ".flush(", ".add(", "db.query(", ".query("):
        assert forbidden not in source_text


class _TrapPermanentHeatSourceRepository:
    """Real runtime proof (not source-text) that the service never calls
    a transaction-owning or mutating method on the repository it was
    given -- every trap method raises immediately if ever invoked."""

    def __init__(self, sources):
        self._sources = sources

    def list_active_by_zone(self, zone_id):
        return list(self._sources)

    def add(self, *a, **k):
        raise AssertionError("add() must never be called by the classifier")

    def flush(self, *a, **k):
        raise AssertionError("flush() must never be called by the classifier")

    def commit(self, *a, **k):
        raise AssertionError("commit() must never be called by the classifier")

    def rollback(self, *a, **k):
        raise AssertionError("rollback() must never be called by the classifier")


class _TrapBurnPermissionRepository:
    def __init__(self, permits):
        self._permits = permits

    def list_valid_for_zone_at(self, zone_id, detected_at_utc):
        return list(self._permits)

    def add(self, *a, **k):
        raise AssertionError("add() must never be called by the classifier")

    def flush(self, *a, **k):
        raise AssertionError("flush() must never be called by the classifier")

    def commit(self, *a, **k):
        raise AssertionError("commit() must never be called by the classifier")

    def rollback(self, *a, **k):
        raise AssertionError("rollback() must never be called by the classifier")


def test_service_never_invokes_repository_transaction_methods_at_runtime():
    service = HeatSourceClassificationService(
        permanent_heat_source_repository=_TrapPermanentHeatSourceRepository([_source()]),
        burn_permission_repository=_TrapBurnPermissionRepository([_permit()]),
    )

    # Raises AssertionError if the service ever touches a trap method --
    # a clean return proves none of them were called.
    service.classify(zone_id=1, latitude=19.0, longitude=100.0, detected_at_utc=_DETECTED_AT, frp=5.0)


def test_service_never_mutates_orm_objects():
    source = _source(latitude=19.0, longitude=100.0, radius_meter=500.0)
    permit = _permit()
    before_source = dict(source.__dict__)
    before_permit = dict(permit.__dict__)
    service, _, _ = _make_service(sources=[source], permits=[permit])

    service.classify(zone_id=1, latitude=19.0, longitude=100.0, detected_at_utc=_DETECTED_AT, frp=5.0)

    assert source.__dict__ == before_source
    assert permit.__dict__ == before_permit


def test_service_never_references_satellite_hotspot():
    # The docstring legitimately *mentions* satellite_hotspot.detected_at_utc
    # (documenting the shared naive-UTC convention) -- what must never exist
    # is an import of, or a reference to, the actual model/table.
    source_text = inspect.getsource(classifier_module)
    assert "from app.models.satellite_hotspot" not in source_text
    assert "import satellite_hotspot" not in source_text
    assert "SatelliteHotspot(" not in source_text
    assert '"satellite_hotspot"' not in source_text
    assert "'satellite_hotspot'" not in source_text


# ---- 33. no risk-score field ---------------------------------------------------


def test_result_contract_has_no_risk_score_field():
    import dataclasses

    for dataclass_type in (HeatSourceEvaluation, HeatSourceClassificationResult):
        for field in dataclasses.fields(dataclass_type):
            lowered = field.name.lower()
            assert "risk" not in lowered
            assert "score" not in lowered
            assert "severity" not in lowered


def test_result_contains_no_orm_objects_or_sensitive_fields():
    import dataclasses

    source = _source(source_name="Sensitive Factory Name")
    permit = _permit(responsible_name="Sensitive Person", contact_phone="0812345678")
    service, _, _ = _make_service(sources=[source], permits=[permit])

    result = service.classify(zone_id=1, latitude=19.0, longitude=100.0, detected_at_utc=_DETECTED_AT)

    def _assert_no_orm_or_sensitive_leak(value):
        assert not isinstance(value, (PermanentHeatSource, BurnPermission))
        if dataclasses.is_dataclass(value) and not isinstance(value, type):
            for f in dataclasses.fields(value):
                _assert_no_orm_or_sensitive_leak(getattr(value, f.name))
        elif isinstance(value, (tuple, list)):
            for item in value:
                _assert_no_orm_or_sensitive_leak(item)
        elif isinstance(value, str):
            assert "Sensitive" not in value
            assert "0812345678" not in value

    _assert_no_orm_or_sensitive_leak(result)


def test_reason_codes_are_deterministic_and_never_duplicated():
    source = _source(
        latitude=19.0, longitude=100.0, radius_meter=500.0,
        normal_start_time=time(6, 0), normal_end_time=time(18, 0),
        normal_frp_min=10.0, normal_frp_max=50.0,
    )
    service, _, _ = _make_service(sources=[source])

    result = service.classify(
        zone_id=1, latitude=19.0, longitude=100.0, detected_at_utc=_DETECTED_AT, frp=20.0
    )

    reason_codes = result.source_evaluations[0].reason_codes
    assert reason_codes == (
        "within_footprint",
        "time_inside_normal_window",
        "frp_inside_normal_range",
        "confirmed_normal_match",
    )
    assert len(reason_codes) == len(set(reason_codes))


def test_reason_codes_outside_footprint_case_is_minimal_and_deterministic():
    source = _source(latitude=19.0, longitude=100.0, radius_meter=10.0)
    service, _, _ = _make_service(sources=[source])

    result = service.classify(zone_id=1, latitude=20.0, longitude=101.0, detected_at_utc=_DETECTED_AT)

    reason_codes = result.source_evaluations[0].reason_codes
    assert reason_codes == ("outside_footprint",)
    assert len(reason_codes) == len(set(reason_codes))


# ---- 34. requires_full_evaluation always True ----------------------------------


def test_requires_full_evaluation_true_with_no_context():
    service, _, _ = _make_service(sources=[], permits=[])
    result = service.classify(zone_id=1, latitude=19.0, longitude=100.0, detected_at_utc=_DETECTED_AT)
    assert result.requires_full_evaluation is True


def test_requires_full_evaluation_true_with_normal_permanent_source_context():
    source = _source(latitude=19.0, longitude=100.0, radius_meter=500.0)
    service, _, _ = _make_service(sources=[source])
    result = service.classify(zone_id=1, latitude=19.0, longitude=100.0, detected_at_utc=_DETECTED_AT)
    assert result.confirmed_normal_source_ids != ()
    assert result.requires_full_evaluation is True


def test_requires_full_evaluation_true_with_valid_permit_context():
    permit = _permit()
    service, _, _ = _make_service(permits=[permit])
    result = service.classify(zone_id=1, latitude=19.0, longitude=100.0, detected_at_utc=_DETECTED_AT)
    assert result.has_valid_burn_permission is True
    assert result.requires_full_evaluation is True


def test_requires_full_evaluation_true_with_combined_source_and_permit_context():
    source = _source(latitude=19.0, longitude=100.0, radius_meter=500.0)
    permit = _permit()
    service, _, _ = _make_service(sources=[source], permits=[permit])
    result = service.classify(zone_id=1, latitude=19.0, longitude=100.0, detected_at_utc=_DETECTED_AT)
    assert result.has_permanent_source_context is True
    assert result.has_valid_burn_permission is True
    assert result.requires_full_evaluation is True


def test_requires_full_evaluation_true_with_abnormal_time_and_frp_context():
    source = _source(
        latitude=19.0, longitude=100.0, radius_meter=500.0,
        normal_start_time=time(6, 0), normal_end_time=time(18, 0),
        normal_frp_min=10.0, normal_frp_max=50.0,
    )
    service, _, _ = _make_service(sources=[source])
    abnormal_time = datetime(2026, 6, 1, 23, 0, 0)  # outside 06:00-18:00

    result = service.classify(
        zone_id=1, latitude=19.0, longitude=100.0, detected_at_utc=abnormal_time, frp=999.0
    )

    evaluation = result.source_evaluations[0]
    assert evaluation.time_status == TIME_STATUS_OUTSIDE
    assert evaluation.frp_status == FRP_STATUS_OUTSIDE
    assert evaluation.is_confirmed_normal_match is False
    assert result.requires_full_evaluation is True


# ---- 35. no external network client --------------------------------------------


def test_no_external_network_client_imported_or_called():
    source_text = inspect.getsource(classifier_module)
    for forbidden in ("import requests", "import httpx", "urllib.request", "http.client", "socket."):
        assert forbidden not in source_text


# ---- 36. no secret-bearing setting accessed ------------------------------------


def test_no_secret_bearing_setting_accessed():
    source_text = inspect.getsource(classifier_module)
    for forbidden in ("FIRMS_MAP_KEY", "get_settings", ".env", "DATABASE_URL"):
        assert forbidden not in source_text
