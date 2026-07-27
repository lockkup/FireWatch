from datetime import datetime

import pytest
from sqlalchemy.exc import OperationalError

from app.core.constants import FIRE_ALERT_STATUS_ACKNOWLEDGED, FIRE_ALERT_STATUS_RESOLVED
from app.models.audit_log import AuditLog
from app.models.fire_alert import FireAlert
from app.models.hotspot_risk_evaluation import HotspotRiskEvaluation
from app.models.monitoring_area import MonitoringArea
from app.models.monitoring_zone import MonitoringZone
from app.models.satellite_hotspot import SatelliteHotspot
from app.models.user import AppUser
from app.services.audit_service import build_audit_context
from app.services.fire_alert_management_service import (
    FireAlertManagementService,
    FireAlertNotFoundError,
    FireAlertPersistenceError,
    InvalidFireAlertTransitionError,
)

# ---- Service tests only. FakeSession is a lightweight, purpose-built
# in-memory stand-in for sqlalchemy.orm.Session -- no real engine, no
# real database connection, no SQLite, no MySQL, no Docker. Mirrors the
# established convention in tests/test_burn_permission_service.py.


def _audit_context():
    return build_audit_context(
        request_id=None,
        http_method="POST",
        route="/api/fire-alerts/1/acknowledge",
        source_ip="127.0.0.1",
        user_agent="pytest-agent",
    )


def _actor(**overrides) -> AppUser:
    defaults = dict(
        user_id=1,
        username="officer.somchai",
        email=None,
        password_hash="x",
        role="operator",
        is_active=True,
        failed_login_count=0,
        locked_until=None,
        password_changed_at=datetime(2026, 1, 1),
    )
    defaults.update(overrides)
    return AppUser(**defaults)


def _criterion_matches(row, criterion) -> bool:
    column_key = criterion.left.key
    value = getattr(row, column_key)
    operator_name = criterion.operator.__name__
    if operator_name == "eq":
        return value == criterion.right.value
    raise NotImplementedError(f"FakeSession does not support operator {operator_name!r}")


class FakeSession:
    def __init__(self) -> None:
        self.commit_count = 0
        self.rollback_count = 0
        self._pending: list = []
        self._alerts: dict[int, FireAlert] = {}
        self._audit_logs: dict[int, AuditLog] = {}
        self._hotspots: dict[int, SatelliteHotspot] = {}
        self._areas: dict[int, MonitoringArea] = {}
        self._zones: dict[int, MonitoringZone] = {}
        self._evaluations: dict[int, HotspotRiskEvaluation] = {}
        self._next_audit_log_id = 1
        self.force_error_on_flush: Exception | None = None
        self.force_error_on_commit: Exception | None = None

    def add(self, obj) -> None:
        self._pending.append(obj)

    def flush(self) -> None:
        for obj in list(self._pending):
            if self.force_error_on_flush is not None and isinstance(obj, (FireAlert, AuditLog)):
                error = self.force_error_on_flush
                self.force_error_on_flush = None
                self._pending.remove(obj)
                raise error
            if isinstance(obj, AuditLog):
                if obj.audit_log_id is None:
                    obj.audit_log_id = self._next_audit_log_id
                    self._next_audit_log_id += 1
                self._audit_logs[obj.audit_log_id] = obj
            self._pending.remove(obj)

    def scalar(self, stmt):
        entity = stmt.column_descriptions[0]["entity"]
        table = {
            FireAlert: self._alerts,
            SatelliteHotspot: self._hotspots,
            MonitoringArea: self._areas,
            MonitoringZone: self._zones,
            HotspotRiskEvaluation: self._evaluations,
        }.get(entity)
        if table is None:
            raise NotImplementedError(f"FakeSession.scalar does not support {entity}")
        candidates = list(table.values())
        for criterion in stmt._where_criteria:
            candidates = [row for row in candidates if _criterion_matches(row, criterion)]
        return candidates[0] if candidates else None

    def scalars(self, stmt):
        entity = stmt.column_descriptions[0]["entity"]
        assert entity is FireAlert
        candidates = list(self._alerts.values())
        for criterion in stmt._where_criteria:
            candidates = [row for row in candidates if _criterion_matches(row, criterion)]
        ordered = sorted(candidates, key=lambda row: (row.created_at, row.alert_id), reverse=True)
        return iter(ordered)

    def commit(self) -> None:
        if self.force_error_on_commit is not None:
            error = self.force_error_on_commit
            self.force_error_on_commit = None
            raise error
        self.commit_count += 1

    def rollback(self) -> None:
        self.rollback_count += 1
        self._pending.clear()

    def _seed_alert(self, **overrides) -> FireAlert:
        defaults = dict(
            alert_id=len(self._alerts) + 1,
            risk_evaluation_id=1,
            hotspot_id=1,
            monitoring_area_id=1,
            zone_id=1,
            alert_type="fire_risk",
            severity="high",
            risk_score=80,
            alert_status="open",
            generation_policy_version="phase3c-v1",
            created_at=datetime(2026, 7, 27, 8, 0, 0),
            updated_at=datetime(2026, 7, 27, 8, 0, 0),
            acknowledged_at=None,
            acknowledged_by=None,
            resolved_at=None,
            resolved_by=None,
        )
        defaults.update(overrides)
        alert = FireAlert(**defaults)
        self._alerts[alert.alert_id] = alert
        return alert


# ---- reads --------------------------------------------------------------


def test_get_alert_returns_existing_alert():
    session = FakeSession()
    alert = session._seed_alert()
    service = FireAlertManagementService(session)

    assert service.get_alert(alert.alert_id) is alert


def test_get_alert_raises_not_found():
    session = FakeSession()
    service = FireAlertManagementService(session)

    with pytest.raises(FireAlertNotFoundError):
        service.get_alert(999)


def test_list_alerts_applies_filters():
    session = FakeSession()
    session._seed_alert(alert_id=1, severity="high")
    session._seed_alert(alert_id=2, severity="critical")
    service = FireAlertManagementService(session)

    results = service.list_alerts(severity="critical")
    assert len(results) == 1
    assert results[0].severity == "critical"


def test_get_alert_context_builds_safe_projection():
    session = FakeSession()
    alert = session._seed_alert(monitoring_area_id=1, zone_id=1)
    session._hotspots[1] = SatelliteHotspot(
        hotspot_id=1,
        provider="NASA_FIRMS",
        source_dataset="VIIRS",
        latitude=19.0,
        longitude=100.0,
        acquisition_date=datetime(2026, 7, 27).date(),
        detected_at_utc=datetime(2026, 7, 27, 7, 30, 0),
        raw_payload={},
        monitoring_area_id=1,
        is_within_monitoring_scope=True,
        ingestion_run_id=1,
        dedup_fingerprint="a" * 64,
    )
    session._areas[1] = MonitoringArea(
        monitoring_area_id=1,
        area_code="AREA-1",
        area_name="Fictional Area",
        province_name="Fictional Province",
        district_name="Fictional District",
        buffer_meter=0,
        is_active=True,
    )
    session._zones[1] = MonitoringZone(
        zone_id=1,
        monitoring_area_id=1,
        area_type_id=1,
        zone_name="Fictional Zone",
        geometry_type="circle",
        geometry_geojson={"type": "Point", "coordinates": [100.0, 19.0]},
        geometry_version="b" * 64,
        center_latitude=19.0,
        center_longitude=100.0,
        radius_meter=1000.0,
        risk_score_adjustment=0,
        priority=0,
        is_active=True,
    )
    session._evaluations[1] = HotspotRiskEvaluation(
        evaluation_id=1,
        hotspot_id=1,
        policy_id=1,
        policy_version="phase3b-v1",
        input_fingerprint="c" * 64,
        evaluation_status="scored",
        monitoring_area_id=1,
        zone_id=1,
        base_score=50,
        zone_adjustment=10,
        raw_score=60,
        final_score=80,
        risk_level="high",
        contributions=[{"factor": "frp", "value": 10}],
        reason_codes=["high_frp"],
        confirmed_normal_source_ids=[],
        valid_permission_ids=[],
        requires_full_evaluation=True,
    )
    service = FireAlertManagementService(session)

    context = service.get_alert_context(alert)

    assert context is not None
    assert context.detected_at_utc == datetime(2026, 7, 27, 7, 30, 0)
    assert context.latitude == 19.0
    assert context.longitude == 100.0
    assert context.monitoring_area_name == "Fictional Area"
    assert context.zone_name == "Fictional Zone"
    assert context.reason_codes == ["high_frp"]
    assert context.contributions == [{"factor": "frp", "value": 10}]


def test_get_alert_context_returns_none_when_hotspot_missing():
    session = FakeSession()
    alert = session._seed_alert()
    service = FireAlertManagementService(session)

    assert service.get_alert_context(alert) is None


# ---- valid transitions ---------------------------------------------------


def test_acknowledge_open_alert_succeeds():
    session = FakeSession()
    alert = session._seed_alert(alert_status="open")
    service = FireAlertManagementService(session)

    result = service.acknowledge(alert.alert_id, actor=_actor(), audit_context=_audit_context())

    assert result.alert_status == FIRE_ALERT_STATUS_ACKNOWLEDGED
    assert result.acknowledged_by == 1
    assert result.acknowledged_at is not None
    assert session.commit_count == 1


def test_resolve_open_alert_directly_succeeds():
    session = FakeSession()
    alert = session._seed_alert(alert_status="open")
    service = FireAlertManagementService(session)

    result = service.resolve(alert.alert_id, actor=_actor(), audit_context=_audit_context())

    assert result.alert_status == FIRE_ALERT_STATUS_RESOLVED
    assert result.resolved_by == 1
    assert result.acknowledged_at is None
    assert result.acknowledged_by is None


def test_resolve_acknowledged_alert_succeeds():
    session = FakeSession()
    alert = session._seed_alert(
        alert_status="acknowledged",
        acknowledged_at=datetime(2026, 7, 27, 9, 0, 0),
        acknowledged_by=2,
    )
    service = FireAlertManagementService(session)

    result = service.resolve(alert.alert_id, actor=_actor(), audit_context=_audit_context())

    assert result.alert_status == FIRE_ALERT_STATUS_RESOLVED
    assert result.acknowledged_by == 2  # untouched
    assert result.resolved_by == 1


# ---- invalid transitions --------------------------------------------------


def test_acknowledge_already_acknowledged_returns_conflict():
    session = FakeSession()
    alert = session._seed_alert(
        alert_status="acknowledged",
        acknowledged_at=datetime(2026, 7, 27, 9, 0, 0),
        acknowledged_by=2,
    )
    service = FireAlertManagementService(session)

    with pytest.raises(InvalidFireAlertTransitionError):
        service.acknowledge(alert.alert_id, actor=_actor(), audit_context=_audit_context())


def test_acknowledge_resolved_returns_conflict():
    session = FakeSession()
    alert = session._seed_alert(
        alert_status="resolved", resolved_at=datetime(2026, 7, 27, 9, 0, 0), resolved_by=2
    )
    service = FireAlertManagementService(session)

    with pytest.raises(InvalidFireAlertTransitionError):
        service.acknowledge(alert.alert_id, actor=_actor(), audit_context=_audit_context())


def test_resolve_already_resolved_returns_conflict():
    session = FakeSession()
    alert = session._seed_alert(
        alert_status="resolved", resolved_at=datetime(2026, 7, 27, 9, 0, 0), resolved_by=2
    )
    service = FireAlertManagementService(session)

    with pytest.raises(InvalidFireAlertTransitionError):
        service.resolve(alert.alert_id, actor=_actor(), audit_context=_audit_context())


@pytest.mark.parametrize(
    "current_status,requested_status",
    [
        ("acknowledged", "acknowledged"),
        ("acknowledged", "open"),
        ("resolved", "open"),
        ("resolved", "acknowledged"),
        ("resolved", "resolved"),
        ("open", "open"),
    ],
)
def test_every_disallowed_transition_is_rejected_by_the_transition_table(
    current_status, requested_status
):
    from app.core.constants import FIRE_ALERT_ALLOWED_TRANSITIONS

    assert (current_status, requested_status) not in FIRE_ALERT_ALLOWED_TRANSITIONS


def test_resolved_is_terminal_for_both_mutations():
    session = FakeSession()
    session._seed_alert(
        alert_id=1,
        alert_status="resolved",
        resolved_at=datetime(2026, 7, 27, 9, 0, 0),
        resolved_by=2,
    )
    service = FireAlertManagementService(session)

    with pytest.raises(InvalidFireAlertTransitionError):
        service.acknowledge(1, actor=_actor(), audit_context=_audit_context())
    with pytest.raises(InvalidFireAlertTransitionError):
        service.resolve(1, actor=_actor(), audit_context=_audit_context())


def test_acknowledge_not_found_raises():
    session = FakeSession()
    service = FireAlertManagementService(session)

    with pytest.raises(FireAlertNotFoundError):
        service.acknowledge(999, actor=_actor(), audit_context=_audit_context())


def test_resolve_not_found_raises():
    session = FakeSession()
    service = FireAlertManagementService(session)

    with pytest.raises(FireAlertNotFoundError):
        service.resolve(999, actor=_actor(), audit_context=_audit_context())


# ---- rollback-exactly-once discipline -------------------------------------


def test_invalid_transition_rolls_back_exactly_once():
    session = FakeSession()
    alert = session._seed_alert(
        alert_status="resolved", resolved_at=datetime(2026, 7, 27, 9, 0, 0), resolved_by=2
    )
    service = FireAlertManagementService(session)

    with pytest.raises(InvalidFireAlertTransitionError):
        service.acknowledge(alert.alert_id, actor=_actor(), audit_context=_audit_context())

    assert session.rollback_count == 1
    assert session.commit_count == 0


def test_not_found_rolls_back_exactly_once():
    session = FakeSession()
    service = FireAlertManagementService(session)

    with pytest.raises(FireAlertNotFoundError):
        service.acknowledge(999, actor=_actor(), audit_context=_audit_context())

    assert session.rollback_count == 1
    assert session.commit_count == 0


def test_flush_failure_rolls_back_exactly_once_and_raises_sanitized_error():
    session = FakeSession()
    alert = session._seed_alert(alert_status="open")
    session.force_error_on_flush = OperationalError(
        "UPDATE fire_alert SET secret='x'", {}, Exception("simulated connection lost: hunter2")
    )
    service = FireAlertManagementService(session)

    with pytest.raises(FireAlertPersistenceError) as excinfo:
        service.acknowledge(alert.alert_id, actor=_actor(), audit_context=_audit_context())

    assert session.rollback_count == 1
    assert "hunter2" not in str(excinfo.value)
    assert "UPDATE" not in str(excinfo.value)


def test_commit_failure_rolls_back_exactly_once_and_raises_sanitized_error():
    session = FakeSession()
    alert = session._seed_alert(alert_status="open")
    session.force_error_on_commit = OperationalError(
        "COMMIT", {}, Exception("simulated connection lost: hunter2")
    )
    service = FireAlertManagementService(session)

    with pytest.raises(FireAlertPersistenceError) as excinfo:
        service.acknowledge(alert.alert_id, actor=_actor(), audit_context=_audit_context())

    assert session.rollback_count == 1
    assert "hunter2" not in str(excinfo.value)


def test_failed_acknowledge_writes_no_audit_row():
    session = FakeSession()
    alert = session._seed_alert(
        alert_status="resolved", resolved_at=datetime(2026, 7, 27, 9, 0, 0), resolved_by=2
    )
    service = FireAlertManagementService(session)

    with pytest.raises(InvalidFireAlertTransitionError):
        service.acknowledge(alert.alert_id, actor=_actor(), audit_context=_audit_context())

    assert len(session._audit_logs) == 0


# ---- audit metadata -------------------------------------------------------


def test_acknowledge_writes_exactly_one_safe_audit_row():
    session = FakeSession()
    alert = session._seed_alert(alert_status="open", severity="critical", monitoring_area_id=5, zone_id=6)
    service = FireAlertManagementService(session)

    service.acknowledge(alert.alert_id, actor=_actor(user_id=3), audit_context=_audit_context())

    assert len(session._audit_logs) == 1
    audit = next(iter(session._audit_logs.values()))
    assert audit.action == "fire_alert.acknowledged"
    assert audit.result == "success"
    assert audit.actor_user_id == 3
    assert audit.metadata_json == {
        "previous_status": "open",
        "new_status": "acknowledged",
        "severity": "critical",
        "monitoring_area_id": 5,
        "zone_id": 6,
    }


def test_resolve_audit_metadata_excludes_sensitive_fields():
    session = FakeSession()
    alert = session._seed_alert(alert_status="open")
    service = FireAlertManagementService(session)

    service.resolve(alert.alert_id, actor=_actor(), audit_context=_audit_context())

    audit = next(iter(session._audit_logs.values()))
    assert audit.action == "fire_alert.resolved"
    assert set(audit.metadata_json.keys()) == {
        "previous_status",
        "new_status",
        "severity",
        "monitoring_area_id",
        "zone_id",
    }
