from datetime import datetime

import pytest
from sqlalchemy.exc import IntegrityError, OperationalError

from app.models.fire_alert import FireAlert
from app.models.hotspot_risk_evaluation import HotspotRiskEvaluation
from app.repositories.fire_alert_repository import FireAlertDuplicateError
from app.services.alert_generation_service import (
    FireAlertGenerationService,
    FireAlertPersistenceError,
)

# ---- Service tests only. FakeDb/FakeAlertRepository below are small
# hand-written stand-ins -- no real database, no real MySQL, no Docker,
# matching tests/test_hotspot_risk_evaluation_service.py's own
# established FakeDb/FakeRepository convention.


class FakeDb:
    def __init__(self) -> None:
        self.commit_count = 0
        self.rollback_count = 0

    def commit(self) -> None:
        self.commit_count += 1

    def rollback(self) -> None:
        self.rollback_count += 1


class FakeAlertRepository:
    def __init__(
        self,
        *,
        existing_by_evaluation_id: dict[int, FireAlert] | None = None,
        raise_on_add: Exception | None = None,
        winner_appears_after_race: FireAlert | None = None,
    ) -> None:
        self._existing = dict(existing_by_evaluation_id or {})
        self._raise_on_add = raise_on_add
        self._winner_appears_after_race = winner_appears_after_race
        self.add_calls: list[FireAlert] = []
        self.get_calls: list[int] = []
        self._next_id = 1000

    def get_by_risk_evaluation_id(self, risk_evaluation_id: int) -> FireAlert | None:
        self.get_calls.append(risk_evaluation_id)
        return self._existing.get(risk_evaluation_id)

    def add(self, alert: FireAlert) -> FireAlert:
        self.add_calls.append(alert)
        if self._raise_on_add is not None:
            error = self._raise_on_add
            if self._winner_appears_after_race is not None:
                self._existing[alert.risk_evaluation_id] = self._winner_appears_after_race
            raise error
        alert.alert_id = self._next_id
        self._next_id += 1
        self._existing[alert.risk_evaluation_id] = alert
        return alert


def _evaluation(**overrides) -> HotspotRiskEvaluation:
    defaults = dict(
        evaluation_id=1,
        hotspot_id=10,
        policy_id=1,
        policy_version="phase3a-v1",
        input_fingerprint="a" * 64,
        evaluation_status="scored",
        monitoring_area_id=5,
        zone_id=7,
        base_score=40,
        zone_adjustment=0,
        raw_score=85,
        final_score=85,
        risk_level="high",
        contributions=[],
        reason_codes=[],
        confirmed_normal_source_ids=[],
        valid_permission_ids=[],
        requires_full_evaluation=True,
    )
    defaults.update(overrides)
    return HotspotRiskEvaluation(**defaults)


# ---- eligible: created ------------------------------------------------------


def test_high_risk_level_creates_alert_with_matching_severity():
    db = FakeDb()
    repo = FakeAlertRepository()
    service = FireAlertGenerationService(db, alert_repository=repo)

    result = service.generate_for_evaluation(_evaluation(risk_level="high", final_score=72))

    assert result.outcome == "created"
    assert result.alert.severity == "high"
    assert result.alert.risk_score == 72
    assert result.alert.alert_type == "fire_risk"
    assert result.alert.alert_status == "open"
    assert result.alert.generation_policy_version == "phase3c-v1"
    assert db.commit_count == 1
    assert db.rollback_count == 0


def test_critical_risk_level_creates_alert_with_matching_severity():
    db = FakeDb()
    repo = FakeAlertRepository()
    service = FireAlertGenerationService(db, alert_repository=repo)

    result = service.generate_for_evaluation(_evaluation(risk_level="critical", final_score=95))

    assert result.outcome == "created"
    assert result.alert.severity == "critical"
    assert db.commit_count == 1


def test_created_alert_copies_hotspot_area_and_zone_from_evaluation():
    db = FakeDb()
    repo = FakeAlertRepository()
    service = FireAlertGenerationService(db, alert_repository=repo)

    result = service.generate_for_evaluation(
        _evaluation(hotspot_id=99, monitoring_area_id=3, zone_id=4)
    )

    assert result.alert.hotspot_id == 99
    assert result.alert.monitoring_area_id == 3
    assert result.alert.zone_id == 4
    assert result.alert.risk_evaluation_id == 1


# ---- not eligible -----------------------------------------------------------


@pytest.mark.parametrize("risk_level", ["low", "watch", "medium"])
def test_low_watch_medium_are_not_eligible_and_perform_no_mutation(risk_level):
    db = FakeDb()
    repo = FakeAlertRepository()
    service = FireAlertGenerationService(db, alert_repository=repo)

    result = service.generate_for_evaluation(_evaluation(risk_level=risk_level, final_score=30))

    assert result.outcome == "not_eligible"
    assert result.alert is None
    assert repo.add_calls == []
    assert repo.get_calls == []
    assert db.commit_count == 0
    assert db.rollback_count == 0


def test_outside_monitoring_scope_is_not_eligible():
    db = FakeDb()
    repo = FakeAlertRepository()
    service = FireAlertGenerationService(db, alert_repository=repo)

    evaluation = _evaluation(
        evaluation_status="outside_monitoring_scope",
        risk_level=None,
        final_score=None,
        monitoring_area_id=None,
        zone_id=None,
        base_score=None,
        zone_adjustment=None,
        raw_score=None,
    )

    result = service.generate_for_evaluation(evaluation)

    assert result.outcome == "not_eligible"
    assert repo.add_calls == []
    assert db.commit_count == 0


def test_configuration_error_never_creates_a_fire_alert():
    db = FakeDb()
    repo = FakeAlertRepository()
    service = FireAlertGenerationService(db, alert_repository=repo)

    evaluation = _evaluation(
        evaluation_status="configuration_error",
        risk_level=None,
        final_score=None,
        monitoring_area_id=None,
        zone_id=None,
        base_score=None,
        zone_adjustment=None,
        raw_score=None,
    )

    result = service.generate_for_evaluation(evaluation)

    assert result.outcome == "not_eligible"
    assert repo.add_calls == []


def test_requires_full_evaluation_never_suppresses_an_eligible_alert():
    db = FakeDb()
    repo = FakeAlertRepository()
    service = FireAlertGenerationService(db, alert_repository=repo)

    result = service.generate_for_evaluation(
        _evaluation(risk_level="high", final_score=70, requires_full_evaluation=True)
    )

    assert result.outcome == "created"


# ---- idempotency: at most one alert per evaluation -------------------------


def test_existing_alert_is_returned_and_no_new_row_is_inserted():
    existing = FireAlert(
        alert_id=1,
        risk_evaluation_id=1,
        hotspot_id=10,
        monitoring_area_id=5,
        zone_id=7,
        alert_type="fire_risk",
        severity="high",
        risk_score=85,
        alert_status="open",
        generation_policy_version="phase3c-v1",
    )
    db = FakeDb()
    repo = FakeAlertRepository(existing_by_evaluation_id={1: existing})
    service = FireAlertGenerationService(db, alert_repository=repo)

    result = service.generate_for_evaluation(_evaluation())

    assert result.outcome == "existing"
    assert result.alert is existing
    assert repo.add_calls == []
    assert db.commit_count == 1
    assert db.rollback_count == 0


# ---- concurrent duplicate race recovery ------------------------------------


def test_duplicate_error_on_insert_recovers_the_winner():
    db = FakeDb()
    repo = FakeAlertRepository(raise_on_add=FireAlertDuplicateError(1))
    winner = FireAlert(
        alert_id=2,
        risk_evaluation_id=1,
        hotspot_id=10,
        monitoring_area_id=5,
        zone_id=7,
        alert_type="fire_risk",
        severity="high",
        risk_score=85,
        alert_status="open",
        generation_policy_version="phase3c-v1",
    )
    repo._winner_appears_after_race = winner
    service = FireAlertGenerationService(db, alert_repository=repo)

    result = service.generate_for_evaluation(_evaluation())

    assert result.outcome == "existing"
    assert result.alert is winner
    assert db.commit_count == 1
    assert db.rollback_count == 0


def test_operational_error_race_recovers_the_winner_via_rollback_and_reselect():
    db = FakeDb()
    winner = FireAlert(
        alert_id=3,
        risk_evaluation_id=1,
        hotspot_id=10,
        monitoring_area_id=5,
        zone_id=7,
        alert_type="fire_risk",
        severity="high",
        risk_score=85,
        alert_status="open",
        generation_policy_version="phase3c-v1",
    )
    repo = FakeAlertRepository(
        raise_on_add=OperationalError("INSERT ...", {}, Exception("Deadlock found")),
        winner_appears_after_race=winner,
    )
    service = FireAlertGenerationService(db, alert_repository=repo)

    result = service.generate_for_evaluation(_evaluation())

    assert result.outcome == "existing"
    assert result.alert is winner
    assert db.rollback_count == 1
    assert db.commit_count == 1


def test_unrelated_database_failure_is_never_masked_as_idempotency_recovery():
    db = FakeDb()
    repo = FakeAlertRepository(
        raise_on_add=OperationalError("INSERT ...", {}, Exception("Lock wait timeout exceeded"))
    )
    service = FireAlertGenerationService(db, alert_repository=repo)

    with pytest.raises(FireAlertPersistenceError):
        service.generate_for_evaluation(_evaluation())

    assert db.rollback_count == 1
    assert db.commit_count == 0


# ---- sanitized database failures -------------------------------------------


def test_persistence_error_never_exposes_raw_driver_text():
    db = FakeDb()
    repo = FakeAlertRepository(
        raise_on_add=OperationalError(
            "INSERT ...", {}, Exception("mysql://root:hunter2@127.0.0.1/firewatch_db")
        )
    )
    service = FireAlertGenerationService(db, alert_repository=repo)

    with pytest.raises(FireAlertPersistenceError) as excinfo:
        service.generate_for_evaluation(_evaluation())

    assert "hunter2" not in str(excinfo.value)
    assert "mysql://" not in str(excinfo.value)
    assert excinfo.value.__cause__ is not None
