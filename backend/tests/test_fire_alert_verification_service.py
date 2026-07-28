from datetime import datetime

import pytest
from sqlalchemy.exc import SQLAlchemyError

from app.models.fire_alert import FireAlert
from app.models.fire_alert_verification import FireAlertVerification
from app.models.user import AppUser
from app.services.audit_service import AuditContext
from app.services.fire_alert_management_service import FireAlertNotFoundError
from app.services.fire_alert_verification_service import (
    FireAlertVerificationDuplicateActiveError,
    FireAlertVerificationInvalidTransitionError,
    FireAlertVerificationNotFoundError,
    FireAlertVerificationPersistenceError,
    FireAlertVerificationService,
)

# ---- Service tests only. Every dependency is a small, purpose-built
# hand-written fake implementing just the methods this service calls --
# no real engine, no real database connection, no SQLite, no MySQL, no
# Docker, matching this project's established convention (see
# tests/test_operational_dashboard_service.py, tests/test_burn_permission_service.py),
# and no unittest.mock usage anywhere in this backend test suite.


class FakeFireAlertRepository:
    def __init__(self, alerts: dict[int, FireAlert] | None = None) -> None:
        self.alerts = alerts or {}
        self.locked_calls: list[int] = []

    def get_by_id(self, alert_id: int):
        return self.alerts.get(alert_id)

    def get_by_id_for_update(self, alert_id: int):
        self.locked_calls.append(alert_id)
        return self.alerts.get(alert_id)


class FakeVerificationRepository:
    def __init__(self, verifications: dict[int, FireAlertVerification] | None = None) -> None:
        self.verifications = verifications or {}
        self._next_id = max(self.verifications.keys(), default=0) + 1
        self.locked_calls: list[int] = []
        self.add_calls = 0
        self.mark_approved_calls: list[dict] = []
        self.mark_rejected_calls: list[dict] = []

    def add(self, verification: FireAlertVerification) -> FireAlertVerification:
        self.add_calls += 1
        verification.verification_id = self._next_id
        self._next_id += 1
        self.verifications[verification.verification_id] = verification
        return verification

    def get_by_id(self, verification_id: int):
        return self.verifications.get(verification_id)

    def get_by_id_for_update(self, verification_id: int):
        self.locked_calls.append(verification_id)
        return self.verifications.get(verification_id)

    def list_by_alert_id(self, alert_id: int):
        return sorted(
            (v for v in self.verifications.values() if v.alert_id == alert_id),
            key=lambda v: (v.submitted_at, v.verification_id),
            reverse=True,
        )

    def find_active_for_alert(self, alert_id: int):
        for v in self.verifications.values():
            if v.alert_id == alert_id and v.review_status in ("pending_review", "approved"):
                return v
        return None

    def mark_approved(self, verification, *, reviewed_at, reviewed_by, review_note):
        self.mark_approved_calls.append(
            {"reviewed_at": reviewed_at, "reviewed_by": reviewed_by, "review_note": review_note}
        )
        verification.review_status = "approved"
        verification.reviewed_at = reviewed_at
        verification.reviewed_by = reviewed_by
        verification.review_note = review_note

    def mark_rejected(self, verification, *, reviewed_at, reviewed_by, review_note):
        self.mark_rejected_calls.append(
            {"reviewed_at": reviewed_at, "reviewed_by": reviewed_by, "review_note": review_note}
        )
        verification.review_status = "rejected"
        verification.reviewed_at = reviewed_at
        verification.reviewed_by = reviewed_by
        verification.review_note = review_note


class FakeAuditService:
    def __init__(self) -> None:
        self.records: list[dict] = []

    def record(self, **kwargs):
        self.records.append(kwargs)


class FakeDb:
    def __init__(self, *, fail_on_commit: bool = False) -> None:
        self.commit_calls = 0
        self.rollback_calls = 0
        self._fail_on_commit = fail_on_commit

    def commit(self):
        if self._fail_on_commit:
            raise SQLAlchemyError("simulated commit failure")
        self.commit_calls += 1

    def rollback(self):
        self.rollback_calls += 1


def _alert(alert_id: int = 1) -> FireAlert:
    return FireAlert(
        alert_id=alert_id,
        risk_evaluation_id=alert_id,
        hotspot_id=1,
        monitoring_area_id=1,
        zone_id=1,
        alert_type="fire_risk",
        severity="high",
        risk_score=80,
        alert_status="open",
        generation_policy_version="phase3c-v1",
        created_at=datetime(2026, 7, 29, 8, 0, 0),
        updated_at=datetime(2026, 7, 29, 8, 0, 0),
    )


def _verification(**overrides) -> FireAlertVerification:
    defaults = dict(
        verification_id=1,
        alert_id=1,
        outcome="confirmed_fire",
        observation_method="field_visit",
        observed_at_utc=datetime(2026, 7, 29, 6, 0, 0),
        verification_note=None,
        review_status="pending_review",
        submitted_by=1,
        submitted_at=datetime(2026, 7, 29, 8, 0, 0),
        reviewed_by=None,
        reviewed_at=None,
        review_note=None,
    )
    defaults.update(overrides)
    return FireAlertVerification(**defaults)


def _actor(user_id: int = 9) -> AppUser:
    return AppUser(
        user_id=user_id,
        username="tester",
        email=None,
        password_hash="x",
        role="operator",
        is_active=True,
        failed_login_count=0,
        locked_until=None,
        password_changed_at=datetime(2026, 1, 1),
    )


def _audit_context() -> AuditContext:
    return AuditContext(
        request_id="00000000-0000-0000-0000-000000000000",
        http_method="POST",
        route="/api/fire-alerts/1/verifications",
        source_ip=None,
        user_agent=None,
    )


def _make_service(
    *,
    alerts=None,
    verifications=None,
    fail_on_commit=False,
):
    alert_repo = FakeFireAlertRepository(alerts or {})
    verification_repo = FakeVerificationRepository(verifications or {})
    audit = FakeAuditService()
    db = FakeDb(fail_on_commit=fail_on_commit)
    service = FireAlertVerificationService(
        db,
        verification_repository=verification_repo,
        fire_alert_repository=alert_repo,
        audit_service=audit,
    )
    return service, alert_repo, verification_repo, audit, db


# ---- list_for_alert -----------------------------------------------------


def test_list_for_alert_raises_not_found_for_missing_alert():
    service, *_ = _make_service(alerts={})
    with pytest.raises(FireAlertNotFoundError):
        service.list_for_alert(1)


def test_list_for_alert_returns_history_newest_first():
    service, _, verification_repo, *_ = _make_service(alerts={1: _alert(1)})
    verification_repo.verifications[1] = _verification(verification_id=1, submitted_at=datetime(2026, 7, 29, 6, 0, 0))
    verification_repo.verifications[2] = _verification(verification_id=2, submitted_at=datetime(2026, 7, 29, 9, 0, 0))
    result = service.list_for_alert(1)
    assert [v.verification_id for v in result] == [2, 1]


# ---- submit ---------------------------------------------------------------


def test_submit_creates_pending_verification():
    service, alert_repo, verification_repo, audit, db = _make_service(alerts={1: _alert(1)})
    result = service.submit(
        1,
        outcome="confirmed_fire",
        observation_method="field_visit",
        observed_at_utc=datetime(2026, 7, 29, 6, 0, 0),
        verification_note="smoke visible",
        actor=_actor(),
        audit_context=_audit_context(),
    )
    assert result.review_status == "pending_review"
    assert result.alert_id == 1
    assert result.submitted_by == 9
    assert db.commit_calls == 1


def test_submit_locks_the_parent_alert_row():
    service, alert_repo, *_ = _make_service(alerts={1: _alert(1)})
    service.submit(
        1,
        outcome="confirmed_fire",
        observation_method="field_visit",
        observed_at_utc=datetime(2026, 7, 29, 6, 0, 0),
        verification_note=None,
        actor=_actor(),
        audit_context=_audit_context(),
    )
    assert alert_repo.locked_calls == [1]


def test_submit_raises_not_found_for_missing_alert():
    service, *_ = _make_service(alerts={})
    with pytest.raises(FireAlertNotFoundError):
        service.submit(
            1,
            outcome="confirmed_fire",
            observation_method="field_visit",
            observed_at_utc=datetime(2026, 7, 29, 6, 0, 0),
            verification_note=None,
            actor=_actor(),
            audit_context=_audit_context(),
        )


def test_submit_blocked_while_pending_exists():
    service, alert_repo, verification_repo, audit, db = _make_service(
        alerts={1: _alert(1)},
        verifications={1: _verification(verification_id=1, review_status="pending_review")},
    )
    with pytest.raises(FireAlertVerificationDuplicateActiveError):
        service.submit(
            1,
            outcome="no_fire",
            observation_method="phone_report",
            observed_at_utc=datetime(2026, 7, 29, 7, 0, 0),
            verification_note=None,
            actor=_actor(),
            audit_context=_audit_context(),
        )
    assert db.commit_calls == 0
    assert db.rollback_calls == 1


def test_submit_blocked_while_approved_exists():
    service, alert_repo, verification_repo, audit, db = _make_service(
        alerts={1: _alert(1)},
        verifications={1: _verification(verification_id=1, review_status="approved", reviewed_by=2, reviewed_at=datetime(2026, 7, 29, 8, 0, 0))},
    )
    with pytest.raises(FireAlertVerificationDuplicateActiveError):
        service.submit(
            1,
            outcome="no_fire",
            observation_method="phone_report",
            observed_at_utc=datetime(2026, 7, 29, 7, 0, 0),
            verification_note=None,
            actor=_actor(),
            audit_context=_audit_context(),
        )


def test_submit_allowed_after_rejection():
    service, alert_repo, verification_repo, audit, db = _make_service(
        alerts={1: _alert(1)},
        verifications={
            1: _verification(
                verification_id=1,
                review_status="rejected",
                reviewed_by=2,
                reviewed_at=datetime(2026, 7, 29, 8, 0, 0),
                review_note="not enough evidence",
            )
        },
    )
    result = service.submit(
        1,
        outcome="confirmed_fire",
        observation_method="field_visit",
        observed_at_utc=datetime(2026, 7, 29, 9, 0, 0),
        verification_note=None,
        actor=_actor(),
        audit_context=_audit_context(),
    )
    assert result.verification_id == 2
    assert result.review_status == "pending_review"
    # The rejected row is preserved, not overwritten.
    assert verification_repo.verifications[1].review_status == "rejected"


def test_submit_writes_exactly_one_audit_row_with_safe_metadata():
    service, alert_repo, verification_repo, audit, db = _make_service(alerts={1: _alert(1)})
    service.submit(
        1,
        outcome="confirmed_fire",
        observation_method="field_visit",
        observed_at_utc=datetime(2026, 7, 29, 6, 0, 0),
        verification_note="secret note contents",
        actor=_actor(),
        audit_context=_audit_context(),
    )
    assert len(audit.records) == 1
    entry = audit.records[0]
    assert entry["action"] == "fire_alert_verification.submitted"
    assert entry["metadata"] == {
        "alert_id": 1,
        "verification_id": 1,
        "outcome": "confirmed_fire",
        "review_status": "pending_review",
    }
    assert "secret note contents" not in str(entry["metadata"])


def test_submit_rolls_back_and_raises_persistence_error_on_commit_failure():
    service, alert_repo, verification_repo, audit, db = _make_service(
        alerts={1: _alert(1)}, fail_on_commit=True
    )
    with pytest.raises(FireAlertVerificationPersistenceError):
        service.submit(
            1,
            outcome="confirmed_fire",
            observation_method="field_visit",
            observed_at_utc=datetime(2026, 7, 29, 6, 0, 0),
            verification_note=None,
            actor=_actor(),
            audit_context=_audit_context(),
        )
    assert db.rollback_calls == 1


# ---- approve --------------------------------------------------------------


def test_approve_transitions_pending_to_approved():
    service, alert_repo, verification_repo, audit, db = _make_service(
        alerts={1: _alert(1)},
        verifications={1: _verification(verification_id=1, review_status="pending_review")},
    )
    result = service.approve(1, 1, review_note="confirmed", actor=_actor(5), audit_context=_audit_context())
    assert result.review_status == "approved"
    assert result.reviewed_by == 5
    assert result.review_note == "confirmed"
    assert db.commit_calls == 1


def test_approve_locks_alert_then_verification():
    service, alert_repo, verification_repo, audit, db = _make_service(
        alerts={1: _alert(1)},
        verifications={1: _verification(verification_id=1, review_status="pending_review")},
    )
    service.approve(1, 1, review_note=None, actor=_actor(), audit_context=_audit_context())
    assert alert_repo.locked_calls == [1]
    assert verification_repo.locked_calls == [1]


def test_approve_raises_not_found_for_missing_alert():
    service, *_ = _make_service(alerts={}, verifications={1: _verification(verification_id=1)})
    with pytest.raises(FireAlertNotFoundError):
        service.approve(1, 1, review_note=None, actor=_actor(), audit_context=_audit_context())


def test_approve_raises_not_found_for_missing_verification():
    service, *_ = _make_service(alerts={1: _alert(1)}, verifications={})
    with pytest.raises(FireAlertVerificationNotFoundError):
        service.approve(1, 999, review_note=None, actor=_actor(), audit_context=_audit_context())


def test_approve_raises_not_found_when_verification_belongs_to_different_alert():
    service, *_ = _make_service(
        alerts={1: _alert(1), 2: _alert(2)},
        verifications={1: _verification(verification_id=1, alert_id=2)},
    )
    with pytest.raises(FireAlertVerificationNotFoundError):
        service.approve(1, 1, review_note=None, actor=_actor(), audit_context=_audit_context())


def test_approve_is_blocked_when_already_approved_terminal():
    service, *_ = _make_service(
        alerts={1: _alert(1)},
        verifications={
            1: _verification(
                verification_id=1,
                review_status="approved",
                reviewed_by=2,
                reviewed_at=datetime(2026, 7, 29, 8, 0, 0),
            )
        },
    )
    with pytest.raises(FireAlertVerificationInvalidTransitionError):
        service.approve(1, 1, review_note=None, actor=_actor(), audit_context=_audit_context())


def test_approve_is_blocked_when_already_rejected_terminal():
    service, *_ = _make_service(
        alerts={1: _alert(1)},
        verifications={
            1: _verification(
                verification_id=1,
                review_status="rejected",
                reviewed_by=2,
                reviewed_at=datetime(2026, 7, 29, 8, 0, 0),
                review_note="no evidence",
            )
        },
    )
    with pytest.raises(FireAlertVerificationInvalidTransitionError):
        service.approve(1, 1, review_note=None, actor=_actor(), audit_context=_audit_context())


def test_approve_writes_exactly_one_audit_row():
    service, alert_repo, verification_repo, audit, db = _make_service(
        alerts={1: _alert(1)},
        verifications={1: _verification(verification_id=1, review_status="pending_review")},
    )
    service.approve(1, 1, review_note="ok", actor=_actor(5), audit_context=_audit_context())
    assert len(audit.records) == 1
    assert audit.records[0]["action"] == "fire_alert_verification.approved"


def test_approve_never_changes_fire_alert_status():
    service, alert_repo, verification_repo, audit, db = _make_service(
        alerts={1: _alert(1)},
        verifications={1: _verification(verification_id=1, review_status="pending_review")},
    )
    service.approve(1, 1, review_note=None, actor=_actor(), audit_context=_audit_context())
    assert alert_repo.alerts[1].alert_status == "open"


def test_approve_rolls_back_on_commit_failure():
    service, alert_repo, verification_repo, audit, db = _make_service(
        alerts={1: _alert(1)},
        verifications={1: _verification(verification_id=1, review_status="pending_review")},
        fail_on_commit=True,
    )
    with pytest.raises(FireAlertVerificationPersistenceError):
        service.approve(1, 1, review_note=None, actor=_actor(), audit_context=_audit_context())
    assert db.rollback_calls == 1


# ---- reject -----------------------------------------------------------------


def test_reject_transitions_pending_to_rejected():
    service, alert_repo, verification_repo, audit, db = _make_service(
        alerts={1: _alert(1)},
        verifications={1: _verification(verification_id=1, review_status="pending_review")},
    )
    result = service.reject(1, 1, review_note="insufficient evidence", actor=_actor(5), audit_context=_audit_context())
    assert result.review_status == "rejected"
    assert result.review_note == "insufficient evidence"


def test_reject_is_blocked_when_not_pending():
    service, *_ = _make_service(
        alerts={1: _alert(1)},
        verifications={
            1: _verification(
                verification_id=1,
                review_status="approved",
                reviewed_by=2,
                reviewed_at=datetime(2026, 7, 29, 8, 0, 0),
            )
        },
    )
    with pytest.raises(FireAlertVerificationInvalidTransitionError):
        service.reject(1, 1, review_note="too late", actor=_actor(), audit_context=_audit_context())


def test_reject_writes_exactly_one_audit_row_without_the_note():
    service, alert_repo, verification_repo, audit, db = _make_service(
        alerts={1: _alert(1)},
        verifications={1: _verification(verification_id=1, review_status="pending_review")},
    )
    service.reject(1, 1, review_note="secret rejection detail", actor=_actor(), audit_context=_audit_context())
    assert len(audit.records) == 1
    assert "secret rejection detail" not in str(audit.records[0]["metadata"])


def test_reject_preserves_the_row_rather_than_deleting_it():
    service, alert_repo, verification_repo, audit, db = _make_service(
        alerts={1: _alert(1)},
        verifications={1: _verification(verification_id=1, review_status="pending_review")},
    )
    service.reject(1, 1, review_note="no evidence", actor=_actor(), audit_context=_audit_context())
    assert 1 in verification_repo.verifications
    assert verification_repo.verifications[1].review_status == "rejected"


def test_reject_rolls_back_on_commit_failure():
    service, alert_repo, verification_repo, audit, db = _make_service(
        alerts={1: _alert(1)},
        verifications={1: _verification(verification_id=1, review_status="pending_review")},
        fail_on_commit=True,
    )
    with pytest.raises(FireAlertVerificationPersistenceError):
        service.reject(1, 1, review_note="no evidence", actor=_actor(), audit_context=_audit_context())
    assert db.rollback_calls == 1
