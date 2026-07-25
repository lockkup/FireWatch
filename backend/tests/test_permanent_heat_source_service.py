from datetime import datetime, time

import pytest
from sqlalchemy.exc import OperationalError

from app.models.audit_log import AuditLog
from app.models.monitoring_zone import MonitoringZone
from app.models.permanent_heat_source import PermanentHeatSource
from app.models.user import AppUser
from app.repositories.monitoring_zone_repository import MonitoringZoneRepository
from app.repositories.permanent_heat_source_repository import PermanentHeatSourceRepository
from app.services.audit_service import build_audit_context
from app.services.permanent_heat_source_service import (
    InvalidMonitoringZoneReferenceError,
    InvalidPermanentHeatSourceFieldsError,
    PermanentHeatSourceNotFoundError,
    PermanentHeatSourcePersistenceError,
    PermanentHeatSourceService,
)

# ---- Service tests only. FakeSession is a lightweight, purpose-built
# in-memory stand-in for sqlalchemy.orm.Session -- no real engine, no
# real database connection, no SQLite, no MySQL, no Docker. Mirrors the
# established convention in tests/test_monitoring_zone_service.py.


def _audit_context():
    return build_audit_context(
        request_id=None,
        http_method="POST",
        route="/api/permanent-heat-sources",
        source_ip="127.0.0.1",
        user_agent="pytest-agent",
    )


def _criterion_matches(row, criterion) -> bool:
    from sqlalchemy.sql.elements import False_, True_

    column_key = criterion.left.key
    value = getattr(row, column_key)
    operator_name = criterion.operator.__name__
    if operator_name == "is_":
        if isinstance(criterion.right, True_):
            return value is True
        if isinstance(criterion.right, False_):
            return value is False
        return value is None
    if operator_name == "eq":
        return value == criterion.right.value
    raise NotImplementedError(f"FakeSession does not support operator {operator_name!r}")


class FakeSession:
    def __init__(self) -> None:
        self.commit_count = 0
        self.rollback_count = 0
        self._pending: list = []
        self._zones: dict[int, MonitoringZone] = {}
        self._sources: dict[int, PermanentHeatSource] = {}
        self._audit_logs: dict[int, AuditLog] = {}
        self._committed_sources: dict[int, PermanentHeatSource] = {}
        self._committed_audit_logs: dict[int, AuditLog] = {}
        self._next_source_id = 1
        self._next_audit_log_id = 1
        self.force_error_on_source_flush: Exception | None = None
        self.force_error_on_audit_flush: Exception | None = None
        self.force_error_on_commit: Exception | None = None

    def add(self, obj) -> None:
        self._pending.append(obj)

    def flush(self) -> None:
        for obj in list(self._pending):
            if isinstance(obj, PermanentHeatSource) and self.force_error_on_source_flush is not None:
                error = self.force_error_on_source_flush
                self.force_error_on_source_flush = None
                self._pending.remove(obj)
                raise error
            if isinstance(obj, AuditLog) and self.force_error_on_audit_flush is not None:
                error = self.force_error_on_audit_flush
                self.force_error_on_audit_flush = None
                self._pending.remove(obj)
                raise error
            if isinstance(obj, PermanentHeatSource):
                if obj.source_id is None:
                    obj.source_id = self._next_source_id
                    self._next_source_id += 1
                self._sources[obj.source_id] = obj
            elif isinstance(obj, AuditLog):
                if obj.audit_log_id is None:
                    obj.audit_log_id = self._next_audit_log_id
                    self._next_audit_log_id += 1
                self._audit_logs[obj.audit_log_id] = obj
            self._pending.remove(obj)

    def scalar(self, stmt):
        entity = stmt.column_descriptions[0]["entity"]
        where = stmt.whereclause
        column_key = where.left.key
        value = where.right.value
        if entity is MonitoringZone:
            source = self._zones
        elif entity is PermanentHeatSource:
            source = self._sources
        else:
            raise NotImplementedError(f"FakeSession.scalar does not support {entity}")
        for row in source.values():
            if getattr(row, column_key) == value:
                return row
        return None

    def scalars(self, stmt):
        entity = stmt.column_descriptions[0]["entity"]
        assert entity is PermanentHeatSource
        candidates = list(self._sources.values())
        for criterion in stmt._where_criteria:
            candidates = [row for row in candidates if _criterion_matches(row, criterion)]
        ordered = sorted(candidates, key=lambda row: row.source_id)
        offset = stmt._offset_clause.value if stmt._offset_clause is not None else 0
        limit = stmt._limit_clause.value if stmt._limit_clause is not None else None
        window = ordered[offset:] if limit is None else ordered[offset : offset + limit]
        return iter(window)

    def commit(self) -> None:
        if self.force_error_on_commit is not None:
            error = self.force_error_on_commit
            self.force_error_on_commit = None
            raise error
        self.commit_count += 1
        self._committed_sources = dict(self._sources)
        self._committed_audit_logs = dict(self._audit_logs)

    def rollback(self) -> None:
        self.rollback_count += 1
        self._pending.clear()
        self._sources = dict(self._committed_sources)
        self._audit_logs = dict(self._committed_audit_logs)


def _service(session_store: "FakeSession | None" = None) -> tuple[PermanentHeatSourceService, FakeSession]:
    session_store = session_store or FakeSession()
    service = PermanentHeatSourceService(
        session_store,
        permanent_heat_source_repository=PermanentHeatSourceRepository(session_store),
        monitoring_zone_repository=MonitoringZoneRepository(session_store),
    )
    return service, session_store


def _seed_zone(session_store: FakeSession, **overrides) -> MonitoringZone:
    defaults = dict(
        zone_id=1,
        monitoring_area_id=1,
        area_type_id=1,
        zone_name="Fictional Zone",
        geometry_type="circle",
        geometry_geojson={"type": "Point", "coordinates": [100.0, 19.0]},
        geometry_version="a" * 64,
        center_latitude=19.0,
        center_longitude=100.0,
        radius_meter=1000.0,
        buffer_meter=None,
        risk_score_adjustment=0,
        priority=0,
        is_active=True,
    )
    defaults.update(overrides)
    zone = MonitoringZone(**defaults)
    session_store._zones[zone.zone_id] = zone
    return zone


def _actor() -> AppUser:
    return AppUser(
        user_id=1,
        username="officer.somchai",
        email=None,
        password_hash="unused",
        role="admin",
        is_active=True,
        password_changed_at=datetime(2026, 1, 1),
    )


_VALID_FIELDS = dict(
    zone_id=1,
    source_name="Fictional Factory",
    source_type="factory",
    latitude=19.0,
    longitude=100.0,
    radius_meter=300.0,
    normal_start_time=None,
    normal_end_time=None,
    normal_frp_min=None,
    normal_frp_max=None,
    is_active=True,
)


def _seed_source(session_store: FakeSession, **overrides) -> PermanentHeatSource:
    defaults = dict(_VALID_FIELDS)
    defaults.update(overrides)
    defaults.setdefault("source_id", session_store._next_source_id)
    session_store._next_source_id = defaults["source_id"] + 1
    source = PermanentHeatSource(**defaults)
    session_store._sources[source.source_id] = source
    session_store._committed_sources[source.source_id] = source
    return source


# ---- 1. valid create ---------------------------------------------------------


def test_valid_create():
    service, session_store = _service()
    _seed_zone(session_store)

    source = service.create(fields=dict(_VALID_FIELDS), actor=_actor(), audit_context=_audit_context())

    assert source.source_id == 1
    assert session_store.commit_count == 1
    assert session_store.rollback_count == 0


# ---- 2. invalid source type ---------------------------------------------------


def test_create_rejects_invalid_source_type():
    service, session_store = _service()
    _seed_zone(session_store)

    fields = dict(_VALID_FIELDS, source_type="landfill")
    with pytest.raises(InvalidPermanentHeatSourceFieldsError):
        service.create(fields=fields, actor=_actor(), audit_context=_audit_context())
    assert session_store._sources == {}


# ---- 3. invalid/non-finite coordinates ----------------------------------------


@pytest.mark.parametrize("bad_latitude", [91.0, -91.0, float("nan"), float("inf")])
def test_create_rejects_invalid_or_non_finite_latitude(bad_latitude):
    service, session_store = _service()
    _seed_zone(session_store)

    fields = dict(_VALID_FIELDS, latitude=bad_latitude)
    with pytest.raises(InvalidPermanentHeatSourceFieldsError):
        service.create(fields=fields, actor=_actor(), audit_context=_audit_context())


# ---- 4. invalid radius ---------------------------------------------------------


@pytest.mark.parametrize("bad_radius", [0.0, -10.0])
def test_create_rejects_invalid_radius(bad_radius):
    service, session_store = _service()
    _seed_zone(session_store)

    fields = dict(_VALID_FIELDS, radius_meter=bad_radius)
    with pytest.raises(InvalidPermanentHeatSourceFieldsError):
        service.create(fields=fields, actor=_actor(), audit_context=_audit_context())


# ---- 5. valid both-NULL times --------------------------------------------------


def test_create_accepts_both_null_times():
    service, session_store = _service()
    _seed_zone(session_store)

    source = service.create(fields=dict(_VALID_FIELDS), actor=_actor(), audit_context=_audit_context())
    assert source.normal_start_time is None
    assert source.normal_end_time is None


# ---- 6. valid paired times including overnight ---------------------------------


def test_create_accepts_paired_overnight_times():
    service, session_store = _service()
    _seed_zone(session_store)

    fields = dict(_VALID_FIELDS, normal_start_time=time(22, 0), normal_end_time=time(4, 0))
    source = service.create(fields=fields, actor=_actor(), audit_context=_audit_context())
    assert source.normal_start_time == time(22, 0)
    assert source.normal_end_time == time(4, 0)


# ---- 7. reject unpaired time fields ---------------------------------------------


def test_create_rejects_unpaired_time_fields():
    service, session_store = _service()
    _seed_zone(session_store)

    fields = dict(_VALID_FIELDS, normal_start_time=time(6, 0), normal_end_time=None)
    with pytest.raises(InvalidPermanentHeatSourceFieldsError):
        service.create(fields=fields, actor=_actor(), audit_context=_audit_context())


# ---- 8. valid both-NULL FRP -----------------------------------------------------


def test_create_accepts_both_null_frp():
    service, session_store = _service()
    _seed_zone(session_store)

    source = service.create(fields=dict(_VALID_FIELDS), actor=_actor(), audit_context=_audit_context())
    assert source.normal_frp_min is None
    assert source.normal_frp_max is None


# ---- 9. valid paired FRP --------------------------------------------------------


def test_create_accepts_paired_frp():
    service, session_store = _service()
    _seed_zone(session_store)

    fields = dict(_VALID_FIELDS, normal_frp_min=10.0, normal_frp_max=50.0)
    source = service.create(fields=fields, actor=_actor(), audit_context=_audit_context())
    assert source.normal_frp_min == 10.0
    assert source.normal_frp_max == 50.0


# ---- 10. reject unpaired FRP -----------------------------------------------------


def test_create_rejects_unpaired_frp():
    service, session_store = _service()
    _seed_zone(session_store)

    fields = dict(_VALID_FIELDS, normal_frp_min=10.0, normal_frp_max=None)
    with pytest.raises(InvalidPermanentHeatSourceFieldsError):
        service.create(fields=fields, actor=_actor(), audit_context=_audit_context())


# ---- 11. reject FRP max below min -------------------------------------------------


def test_create_rejects_frp_max_below_min():
    service, session_store = _service()
    _seed_zone(session_store)

    fields = dict(_VALID_FIELDS, normal_frp_min=50.0, normal_frp_max=10.0)
    with pytest.raises(InvalidPermanentHeatSourceFieldsError):
        service.create(fields=fields, actor=_actor(), audit_context=_audit_context())


# ---- 12-15. partial update ---------------------------------------------------------


def test_update_partial_change_merges_with_existing_state():
    service, session_store = _service()
    _seed_zone(session_store)
    source = _seed_source(session_store, normal_start_time=time(6, 0), normal_end_time=time(18, 0))

    updated = service.update(
        source.source_id, changes={"source_name": "Renamed"}, actor=_actor(), audit_context=_audit_context()
    )

    assert updated.source_name == "Renamed"
    # Untouched paired fields keep their existing, already-valid state.
    assert updated.normal_start_time == time(6, 0)
    assert updated.normal_end_time == time(18, 0)


def test_update_explicit_null_pair_clearing_succeeds():
    service, session_store = _service()
    _seed_zone(session_store)
    source = _seed_source(session_store, normal_start_time=time(6, 0), normal_end_time=time(18, 0))

    updated = service.update(
        source.source_id,
        changes={"normal_start_time": None, "normal_end_time": None},
        actor=_actor(),
        audit_context=_audit_context(),
    )

    assert updated.normal_start_time is None
    assert updated.normal_end_time is None


def test_update_rejects_clearing_only_one_paired_time_field():
    service, session_store = _service()
    _seed_zone(session_store)
    source = _seed_source(session_store, normal_start_time=time(6, 0), normal_end_time=time(18, 0))

    with pytest.raises(InvalidPermanentHeatSourceFieldsError):
        service.update(
            source.source_id,
            changes={"normal_start_time": None},
            actor=_actor(),
            audit_context=_audit_context(),
        )
    # Nothing mutated on failure.
    assert session_store._sources[source.source_id].normal_start_time == time(6, 0)


def test_update_rejects_setting_only_one_paired_frp_field_when_previously_unset():
    service, session_store = _service()
    _seed_zone(session_store)
    source = _seed_source(session_store)  # both FRP fields null

    with pytest.raises(InvalidPermanentHeatSourceFieldsError):
        service.update(
            source.source_id,
            changes={"normal_frp_min": 10.0},
            actor=_actor(),
            audit_context=_audit_context(),
        )


def test_update_rejects_clearing_only_one_paired_frp_field():
    service, session_store = _service()
    _seed_zone(session_store)
    source = _seed_source(session_store, normal_frp_min=10.0, normal_frp_max=50.0)

    with pytest.raises(InvalidPermanentHeatSourceFieldsError):
        service.update(
            source.source_id,
            changes={"normal_frp_max": None},
            actor=_actor(),
            audit_context=_audit_context(),
        )


def test_update_retains_valid_frp_pair_when_only_one_boundary_changed():
    service, session_store = _service()
    _seed_zone(session_store)
    source = _seed_source(session_store, normal_frp_min=10.0, normal_frp_max=50.0)

    updated = service.update(
        source.source_id, changes={"normal_frp_max": 100.0}, actor=_actor(), audit_context=_audit_context()
    )
    assert updated.normal_frp_min == 10.0
    assert updated.normal_frp_max == 100.0


def test_update_rejects_when_retained_frp_boundary_becomes_invalid():
    service, session_store = _service()
    _seed_zone(session_store)
    source = _seed_source(session_store, normal_frp_min=10.0, normal_frp_max=50.0)

    with pytest.raises(InvalidPermanentHeatSourceFieldsError):
        service.update(
            source.source_id,
            changes={"normal_frp_max": 5.0},  # retained min=10.0 now exceeds new max=5.0
            actor=_actor(),
            audit_context=_audit_context(),
        )
    assert session_store._sources[source.source_id].normal_frp_max == 50.0


def test_update_rejects_reject_empty_update_is_schema_responsibility_not_service():
    # The service itself does not reject an empty changes dict -- that is
    # PermanentHeatSourceUpdate's own _reject_empty_update responsibility
    # (see the schema test file / endpoint test for the 422 case). This
    # documents the boundary: an empty dict at the service layer is a
    # no-op update that still succeeds.
    service, session_store = _service()
    _seed_zone(session_store)
    source = _seed_source(session_store)

    updated = service.update(source.source_id, changes={}, actor=_actor(), audit_context=_audit_context())
    assert updated.source_id == source.source_id


# ---- 16-17. active-zone reference validation -----------------------------------


def test_create_requires_active_monitoring_zone():
    service, session_store = _service()
    _seed_zone(session_store, is_active=False)

    with pytest.raises(InvalidMonitoringZoneReferenceError):
        service.create(fields=dict(_VALID_FIELDS), actor=_actor(), audit_context=_audit_context())
    assert session_store._sources == {}


def test_create_rejects_missing_zone():
    service, session_store = _service()
    # No zone seeded at all.
    with pytest.raises(InvalidMonitoringZoneReferenceError):
        service.create(fields=dict(_VALID_FIELDS), actor=_actor(), audit_context=_audit_context())


def test_update_zone_change_requires_active_monitoring_zone():
    service, session_store = _service()
    _seed_zone(session_store, zone_id=1)
    _seed_zone(session_store, zone_id=2, is_active=False)
    source = _seed_source(session_store, zone_id=1)

    with pytest.raises(InvalidMonitoringZoneReferenceError):
        service.update(source.source_id, changes={"zone_id": 2}, actor=_actor(), audit_context=_audit_context())


def test_update_without_zone_change_does_not_require_zone_lookup():
    service, session_store = _service()
    _seed_zone(session_store, zone_id=1)
    source = _seed_source(session_store, zone_id=1)

    updated = service.update(
        source.source_id, changes={"source_name": "Renamed"}, actor=_actor(), audit_context=_audit_context()
    )
    assert updated.zone_id == 1


def test_update_unchanged_zone_id_remains_valid_even_if_that_zone_later_became_inactive():
    # Documents the approved policy exactly (Phase 2.9C1 review section
    # F): an update that does not touch zone_id must never be blocked
    # just because the source's *existing* zone was independently
    # deactivated afterward -- only assigning a NEW/different inactive
    # zone must fail. Matches MonitoringZoneService's identical
    # area_type_id-unchanged behavior.
    service, session_store = _service()
    _seed_zone(session_store, zone_id=1, is_active=False)
    source = _seed_source(session_store, zone_id=1)

    updated = service.update(
        source.source_id, changes={"source_name": "Renamed"}, actor=_actor(), audit_context=_audit_context()
    )
    assert updated.zone_id == 1
    assert updated.source_name == "Renamed"


def test_update_rejects_explicit_null_zone_id():
    # Found during adversarial review: `if new_zone_id is not None and
    # new_zone_id != source.zone_id` skips validation entirely when the
    # client explicitly sends zone_id: null, because `None is not None`
    # is False -- so it fell through to apply_changes(), which would
    # setattr(source, "zone_id", None), violating the NOT NULL
    # foreign-key column and only failing (with a misleading 503) once
    # it reached a real database's constraint. zone_id must be rejected
    # as an invalid reference before any mutation, exactly like any
    # other invalid zone_id.
    service, session_store = _service()
    _seed_zone(session_store, zone_id=1)
    source = _seed_source(session_store, zone_id=1)

    with pytest.raises(InvalidMonitoringZoneReferenceError):
        service.update(
            source.source_id, changes={"zone_id": None}, actor=_actor(), audit_context=_audit_context()
        )

    assert session_store._sources[source.source_id].zone_id == 1


# ---- 18. validation occurs before ORM mutation ----------------------------------


def test_validation_failure_leaves_no_partial_orm_mutation():
    service, session_store = _service()
    _seed_zone(session_store)
    source = _seed_source(session_store, source_name="Original")

    with pytest.raises(InvalidPermanentHeatSourceFieldsError):
        service.update(
            source.source_id,
            changes={"source_name": "Changed", "normal_frp_min": 10.0},
            actor=_actor(),
            audit_context=_audit_context(),
        )

    assert session_store._sources[source.source_id].source_name == "Original"
    assert session_store.commit_count == 0


# ---- 19-20. list filters/pagination/ordering ------------------------------------


def test_list_filters_and_pagination():
    service, session_store = _service()
    _seed_zone(session_store, zone_id=1)
    _seed_zone(session_store, zone_id=2)
    _seed_source(session_store, zone_id=1, source_type="factory")
    _seed_source(session_store, zone_id=2, source_type="incinerator")
    _seed_source(session_store, zone_id=1, source_type="incinerator", is_active=False)

    by_zone = service.list(zone_id=1)
    assert {s.zone_id for s in by_zone} == {1}

    by_type = service.list(source_type="incinerator")
    assert {s.source_type for s in by_type} == {"incinerator"}

    by_active = service.list(is_active=True)
    assert all(s.is_active for s in by_active)
    assert len(by_active) == 2

    # is_active=False must not be skipped by an accidental truthiness
    # check (`if is_active:` would wrongly treat False as "no filter").
    by_inactive = service.list(is_active=False)
    assert len(by_inactive) == 1
    assert all(s.is_active is False for s in by_inactive)

    paged = service.list(skip=1, limit=1)
    assert len(paged) == 1


def test_list_orders_deterministically_by_source_id():
    service, session_store = _service()
    _seed_zone(session_store)
    third = _seed_source(session_store, source_name="C")
    first = _seed_source(session_store, source_name="A")
    second = _seed_source(session_store, source_name="B")

    result = service.list()
    assert [s.source_id for s in result] == sorted([first.source_id, second.source_id, third.source_id])


# ---- 21. get by id / not found ---------------------------------------------------


def test_get_by_id_returns_existing_row():
    service, session_store = _service()
    _seed_zone(session_store)
    source = _seed_source(session_store)

    assert service.get_by_id(source.source_id) is source


def test_get_by_id_raises_not_found():
    service, session_store = _service()
    with pytest.raises(PermanentHeatSourceNotFoundError):
        service.get_by_id(999)


def test_update_raises_not_found():
    service, session_store = _service()
    with pytest.raises(PermanentHeatSourceNotFoundError):
        service.update(999, changes={"source_name": "X"}, actor=_actor(), audit_context=_audit_context())


def test_deactivate_raises_not_found():
    service, session_store = _service()
    with pytest.raises(PermanentHeatSourceNotFoundError):
        service.deactivate(999, actor=_actor(), audit_context=_audit_context())


# ---- 22. update -------------------------------------------------------------------


def test_update_persists_changes_and_commits_once():
    service, session_store = _service()
    _seed_zone(session_store)
    source = _seed_source(session_store)

    service.update(
        source.source_id, changes={"radius_meter": 999.0}, actor=_actor(), audit_context=_audit_context()
    )

    assert session_store._sources[source.source_id].radius_meter == 999.0
    assert session_store.commit_count == 1


# ---- 23-24. deactivate / no hard delete --------------------------------------------


def test_deactivate_sets_is_active_false():
    service, session_store = _service()
    _seed_zone(session_store)
    source = _seed_source(session_store, is_active=True)

    service.deactivate(source.source_id, actor=_actor(), audit_context=_audit_context())

    assert session_store._sources[source.source_id].is_active is False


def test_deactivate_never_removes_the_row():
    service, session_store = _service()
    _seed_zone(session_store)
    source = _seed_source(session_store)

    service.deactivate(source.source_id, actor=_actor(), audit_context=_audit_context())

    assert source.source_id in session_store._sources


def test_deactivate_is_idempotent():
    service, session_store = _service()
    _seed_zone(session_store)
    source = _seed_source(session_store, is_active=False)

    service.deactivate(source.source_id, actor=_actor(), audit_context=_audit_context())

    assert session_store._sources[source.source_id].is_active is False
    assert session_store.commit_count == 1


def test_service_has_no_hard_delete_method():
    assert not hasattr(PermanentHeatSourceService, "delete")
    assert not hasattr(PermanentHeatSourceService, "hard_delete")


# ---- 25. overlapping sources allowed -------------------------------------------


def test_overlapping_sources_and_duplicate_names_allowed():
    service, session_store = _service()
    _seed_zone(session_store)

    first = service.create(fields=dict(_VALID_FIELDS), actor=_actor(), audit_context=_audit_context())
    second = service.create(fields=dict(_VALID_FIELDS), actor=_actor(), audit_context=_audit_context())

    assert first.source_id != second.source_id
    assert first.source_name == second.source_name
    assert first.latitude == second.latitude == 19.0


# ---- 26. repository never commits/rolls back -------------------------------------


def test_repository_never_calls_commit_or_rollback():
    from pathlib import Path

    source_text = (
        Path(__file__).resolve().parent.parent
        / "app"
        / "repositories"
        / "permanent_heat_source_repository.py"
    ).read_text(encoding="utf-8")
    assert "commit()" not in source_text
    assert "rollback()" not in source_text


# ---- 27. service commit ownership -------------------------------------------------


def test_create_commits_exactly_once():
    service, session_store = _service()
    _seed_zone(session_store)
    service.create(fields=dict(_VALID_FIELDS), actor=_actor(), audit_context=_audit_context())
    assert session_store.commit_count == 1


def test_update_commits_exactly_once():
    service, session_store = _service()
    _seed_zone(session_store)
    source = _seed_source(session_store)
    service.update(source.source_id, changes={"source_name": "X"}, actor=_actor(), audit_context=_audit_context())
    assert session_store.commit_count == 1


def test_deactivate_commits_exactly_once():
    service, session_store = _service()
    _seed_zone(session_store)
    source = _seed_source(session_store)
    service.deactivate(source.source_id, actor=_actor(), audit_context=_audit_context())
    assert session_store.commit_count == 1


# ---- 28. rollback on repository/audit/commit failure -------------------------------


def test_create_source_flush_failure_rolls_back():
    service, session_store = _service()
    _seed_zone(session_store)
    session_store.force_error_on_source_flush = OperationalError(
        "INSERT INTO permanent_heat_source ...", {}, Exception("simulated connection lost")
    )

    with pytest.raises(PermanentHeatSourcePersistenceError):
        service.create(fields=dict(_VALID_FIELDS), actor=_actor(), audit_context=_audit_context())

    assert session_store.commit_count == 0
    assert session_store.rollback_count == 1
    assert session_store._sources == {}
    assert session_store._audit_logs == {}


def test_create_audit_flush_failure_rolls_back():
    service, session_store = _service()
    _seed_zone(session_store)
    session_store.force_error_on_audit_flush = OperationalError(
        "INSERT INTO audit_log ...", {}, Exception("simulated connection lost")
    )

    with pytest.raises(PermanentHeatSourcePersistenceError):
        service.create(fields=dict(_VALID_FIELDS), actor=_actor(), audit_context=_audit_context())

    assert session_store.commit_count == 0
    assert session_store.rollback_count == 1
    assert session_store._sources == {}
    assert session_store._audit_logs == {}


def test_create_persistence_error_does_not_leak_driver_text():
    service, session_store = _service()
    _seed_zone(session_store)
    session_store.force_error_on_source_flush = OperationalError(
        "INSERT INTO permanent_heat_source (secret_column) VALUES ('sensitive-value')",
        {},
        Exception("simulated connection lost: password=hunter2"),
    )

    with pytest.raises(PermanentHeatSourcePersistenceError) as exc_info:
        service.create(fields=dict(_VALID_FIELDS), actor=_actor(), audit_context=_audit_context())

    message = str(exc_info.value)
    assert "sensitive-value" not in message
    assert "hunter2" not in message
    assert "INSERT INTO" not in message


def test_create_commit_failure_rolls_back():
    service, session_store = _service()
    _seed_zone(session_store)
    session_store.force_error_on_commit = OperationalError(
        "COMMIT", {}, Exception("simulated connection lost")
    )

    with pytest.raises(PermanentHeatSourcePersistenceError):
        service.create(fields=dict(_VALID_FIELDS), actor=_actor(), audit_context=_audit_context())

    assert session_store.commit_count == 0
    assert session_store.rollback_count == 1
    assert session_store._sources == {}


def test_deactivate_audit_flush_failure_rolls_back():
    service, session_store = _service()
    _seed_zone(session_store)
    source = _seed_source(session_store)
    audit_count_before = len(session_store._audit_logs)
    session_store.force_error_on_audit_flush = OperationalError(
        "INSERT INTO audit_log ...", {}, Exception("simulated connection lost")
    )

    with pytest.raises(PermanentHeatSourcePersistenceError):
        service.deactivate(source.source_id, actor=_actor(), audit_context=_audit_context())

    assert session_store.rollback_count == 1
    assert len(session_store._audit_logs) == audit_count_before


# ---- 29. audit metadata exact and safe ---------------------------------------------


def test_create_audit_metadata_is_exact_and_safe():
    service, session_store = _service()
    _seed_zone(session_store)

    service.create(
        fields=dict(_VALID_FIELDS, source_name="Should Never Appear In Audit"),
        actor=_actor(),
        audit_context=_audit_context(),
    )

    audit_row = next(iter(session_store._audit_logs.values()))
    metadata = audit_row.metadata_json
    assert metadata == {"zone_id": 1, "source_type": "factory", "is_active": True}
    assert "source_name" not in metadata
    assert "latitude" not in metadata
    assert "longitude" not in metadata
    assert "radius_meter" not in metadata
    assert "normal_start_time" not in metadata
    assert "normal_frp_min" not in metadata


def test_update_audit_metadata_never_contains_sensitive_fields():
    service, session_store = _service()
    _seed_zone(session_store)
    source = _seed_source(session_store)

    service.update(
        source.source_id,
        changes={"source_name": "Renamed Sensitive Value"},
        actor=_actor(),
        audit_context=_audit_context(),
    )

    audit_row = next(
        row for row in session_store._audit_logs.values() if row.action == "permanent_heat_source.updated"
    )
    assert "source_name" not in audit_row.metadata_json
    assert "Renamed Sensitive Value" not in str(audit_row.metadata_json)


def test_deactivate_audit_metadata_reflects_deactivated_state():
    service, session_store = _service()
    _seed_zone(session_store)
    source = _seed_source(session_store)

    service.deactivate(source.source_id, actor=_actor(), audit_context=_audit_context())

    audit_row = next(
        row for row in session_store._audit_logs.values() if row.action == "permanent_heat_source.deactivated"
    )
    assert audit_row.metadata_json == {"zone_id": 1, "source_type": "factory", "is_active": False}


class _TrapPermanentHeatSourceRepository:
    """Real runtime proof (not source-text) that the service never calls
    a transaction-owning method on the repository object it was given --
    every trap method raises immediately if ever invoked. Mirrors the
    identical pattern used for heat_source_classification_service.py's
    own tests (Phase 2.9B)."""

    def __init__(self, sources: dict[int, PermanentHeatSource]) -> None:
        self._sources = sources

    def get_by_id(self, source_id):
        return self._sources.get(source_id)

    def list(self, **kwargs):
        return list(self._sources.values())

    def create(self, **kwargs):
        raise AssertionError("create() should not be reached in this trap scenario")

    def apply_changes(self, source, changes):
        for key, value in changes.items():
            setattr(source, key, value)

    def commit(self, *a, **k):
        raise AssertionError("commit() must never be called on the repository")

    def rollback(self, *a, **k):
        raise AssertionError("rollback() must never be called on the repository")

    def delete(self, *a, **k):
        raise AssertionError("delete() must never be called on the repository")


def test_service_never_calls_transaction_methods_on_the_repository_at_runtime():
    session_store = FakeSession()
    _seed_zone(session_store)
    source = PermanentHeatSource(**dict(_VALID_FIELDS, source_id=1))
    trap_repo = _TrapPermanentHeatSourceRepository({1: source})
    service = PermanentHeatSourceService(
        session_store,
        permanent_heat_source_repository=trap_repo,
        monitoring_zone_repository=MonitoringZoneRepository(session_store),
    )

    # Raises AssertionError if the service ever touches a trap method on
    # the repository -- a clean return proves none of them were called.
    service.update(1, changes={"source_name": "Renamed"}, actor=_actor(), audit_context=_audit_context())
    service.deactivate(1, actor=_actor(), audit_context=_audit_context())


# ---- 30. no classifier-cache invalidation call --------------------------------------


def test_service_never_references_a_prepared_geometry_cache():
    # The docstring legitimately *mentions* PreparedGeometryCache
    # (explaining why no cache is used here) -- what must never exist is
    # an import of it, or a call to invalidate anything.
    from pathlib import Path

    source_text = (
        Path(__file__).resolve().parent.parent
        / "app"
        / "services"
        / "permanent_heat_source_service.py"
    ).read_text(encoding="utf-8")
    assert "import PreparedGeometryCache" not in source_text
    assert "from app.services.zone_classification_service" not in source_text
    assert ".invalidate(" not in source_text
