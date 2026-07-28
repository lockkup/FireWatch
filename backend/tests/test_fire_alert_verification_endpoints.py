from datetime import datetime

import pytest
from fastapi.testclient import TestClient

from app.core.config import get_settings
from app.core.database import get_db
from app.core.security import hash_password, now_naive_utc
from app.main import app
from app.models.audit_log import AuditLog
from app.models.fire_alert import FireAlert
from app.models.fire_alert_verification import FireAlertVerification
from app.models.user import AppUser
from app.models.user_session import UserSession

# ---- HTTP contract tests only, via FastAPI's in-process TestClient (no
# real network socket) against the real, unmodified production app
# (app.main.app). get_db is overridden with an in-memory FakeSession
# double -- no real engine, no SQLite, no MySQL, no Docker. Mirrors the
# established convention in tests/test_fire_alert_endpoints.py.

DUMMY_PASSWORD = "correct-horse-battery-staple-12"
_CSRF_HEADER_NAME = "x-csrf-token"


def _criterion_matches(row, criterion) -> bool:
    column_key = criterion.left.key
    value = getattr(row, column_key)
    operator_name = criterion.operator.__name__
    if operator_name == "eq":
        return value == criterion.right.value
    if operator_name == "in_op":
        return value in criterion.right.value
    raise NotImplementedError(f"FakeSession does not support operator {operator_name!r}")


class FakeSession:
    def __init__(self) -> None:
        self.commit_count = 0
        self.rollback_count = 0
        self._pending: list = []
        self._users: dict[int, AppUser] = {}
        self._sessions: dict[int, UserSession] = {}
        self._audit_logs: dict[int, AuditLog] = {}
        self._alerts: dict[int, FireAlert] = {}
        self._verifications: dict[int, FireAlertVerification] = {}
        self._next_user_id = 1
        self._next_session_id = 1
        self._next_audit_log_id = 1
        self._next_verification_id = 1
        self.force_error_on_flush: Exception | None = None

    def add(self, obj) -> None:
        self._pending.append(obj)

    def flush(self) -> None:
        if self.force_error_on_flush is not None:
            error = self.force_error_on_flush
            self.force_error_on_flush = None
            raise error
        for obj in list(self._pending):
            if isinstance(obj, AppUser):
                if obj.user_id is None:
                    obj.user_id = self._next_user_id
                    self._next_user_id += 1
                self._users[obj.user_id] = obj
            elif isinstance(obj, UserSession):
                if obj.session_id is None:
                    obj.session_id = self._next_session_id
                    self._next_session_id += 1
                self._sessions[obj.session_id] = obj
            elif isinstance(obj, AuditLog):
                if obj.audit_log_id is None:
                    obj.audit_log_id = self._next_audit_log_id
                    self._next_audit_log_id += 1
                self._audit_logs[obj.audit_log_id] = obj
            elif isinstance(obj, FireAlertVerification):
                if obj.verification_id is None:
                    obj.verification_id = self._next_verification_id
                    self._next_verification_id += 1
                now = now_naive_utc()
                if obj.submitted_at is None:
                    obj.submitted_at = now
                if obj.created_at is None:
                    obj.created_at = now
                if obj.updated_at is None:
                    obj.updated_at = now
                self._verifications[obj.verification_id] = obj
            elif isinstance(obj, FireAlert):
                self._alerts[obj.alert_id] = obj
            self._pending.remove(obj)

    def scalar(self, stmt):
        entity = stmt.column_descriptions[0]["entity"]
        if entity is AppUser:
            where = stmt.whereclause
            column_key = where.left.key
            value = where.right.value
            for user in self._users.values():
                if getattr(user, column_key) == value:
                    return user
            return None
        if entity is UserSession:
            compiled = stmt.compile()
            token_hash = None
            for key, value in compiled.params.items():
                if key.startswith("session_token_hash"):
                    token_hash = value
            for session in self._sessions.values():
                if session.session_token_hash != token_hash:
                    continue
                if session.revoked_at is not None:
                    continue
                if session.expires_at <= now_naive_utc():
                    continue
                return session
            return None
        table = {
            FireAlert: self._alerts,
            FireAlertVerification: self._verifications,
        }.get(entity)
        if table is None:
            raise NotImplementedError(f"FakeSession.scalar does not support {entity}")
        candidates = list(table.values())
        for criterion in stmt._where_criteria:
            candidates = [row for row in candidates if _criterion_matches(row, criterion)]
        return candidates[0] if candidates else None

    def scalars(self, stmt):
        entity = stmt.column_descriptions[0]["entity"]
        assert entity is FireAlertVerification
        candidates = list(self._verifications.values())
        for criterion in stmt._where_criteria:
            candidates = [row for row in candidates if _criterion_matches(row, criterion)]
        ordered = sorted(
            candidates, key=lambda row: (row.submitted_at, row.verification_id), reverse=True
        )
        return iter(ordered)

    def commit(self) -> None:
        self.commit_count += 1

    def rollback(self) -> None:
        self.rollback_count += 1
        self._pending.clear()

    def close(self) -> None:
        pass


@pytest.fixture
def fake_db():
    session_store = FakeSession()

    def _override_get_db():
        yield session_store

    app.dependency_overrides[get_db] = _override_get_db
    yield session_store
    app.dependency_overrides.pop(get_db, None)


@pytest.fixture
def client(fake_db):
    return TestClient(app)


def _seed_user(fake_db: FakeSession, **overrides) -> AppUser:
    defaults = dict(
        username="officer.somchai",
        email=None,
        password_hash=hash_password(DUMMY_PASSWORD),
        role="admin",
        is_active=True,
        failed_login_count=0,
        locked_until=None,
        password_changed_at=datetime(2026, 1, 1),
    )
    defaults.update(overrides)
    user = AppUser(**defaults)
    fake_db.add(user)
    fake_db.flush()
    return user


def _seed_alert(fake_db: FakeSession, alert_id: int = 1, **overrides) -> FireAlert:
    defaults = dict(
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
        created_at=datetime(2026, 7, 27, 8, 0, 0),
        updated_at=datetime(2026, 7, 27, 8, 0, 0),
        acknowledged_at=None,
        acknowledged_by=None,
        resolved_at=None,
        resolved_by=None,
    )
    defaults.update(overrides)
    alert = FireAlert(**defaults)
    fake_db._alerts[alert.alert_id] = alert
    return alert


def _seed_verification(fake_db: FakeSession, verification_id: int = 1, **overrides) -> FireAlertVerification:
    defaults = dict(
        verification_id=verification_id,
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
        created_at=datetime(2026, 7, 29, 8, 0, 0),
        updated_at=datetime(2026, 7, 29, 8, 0, 0),
    )
    defaults.update(overrides)
    verification = FireAlertVerification(**defaults)
    fake_db._verifications[verification.verification_id] = verification
    return verification


def _login(client: TestClient, username: str = "officer.somchai") -> None:
    response = client.post("/api/auth/login", json={"username": username, "password": DUMMY_PASSWORD})
    assert response.status_code == 200


def _csrf_headers(client: TestClient) -> dict:
    settings = get_settings()
    csrf_cookie_value = client.cookies.get(settings.AUTH_CSRF_COOKIE_NAME)
    return {_CSRF_HEADER_NAME: csrf_cookie_value} if csrf_cookie_value else {}


SUBMIT_BODY = {
    "outcome": "confirmed_fire",
    "observation_method": "field_visit",
    "observed_at_utc": "2026-07-29T06:00:00",
    "verification_note": "smoke visible on ridge",
}


# ---- authentication ---------------------------------------------------


def test_list_requires_authentication(client, fake_db):
    _seed_alert(fake_db)
    assert client.get("/api/fire-alerts/1/verifications").status_code == 401


def test_submit_requires_authentication(client, fake_db):
    _seed_alert(fake_db)
    assert client.post("/api/fire-alerts/1/verifications", json=SUBMIT_BODY).status_code == 401


def test_approve_requires_authentication(client, fake_db):
    _seed_alert(fake_db)
    _seed_verification(fake_db)
    assert client.post("/api/fire-alerts/1/verifications/1/approve", json={}).status_code == 401


def test_reject_requires_authentication(client, fake_db):
    _seed_alert(fake_db)
    _seed_verification(fake_db)
    assert client.post("/api/fire-alerts/1/verifications/1/reject", json={"review_note": "no evidence"}).status_code == 401


# ---- RBAC: list -- every role allowed ----------------------------------


@pytest.mark.parametrize("role", ["admin", "operator", "field_officer", "viewer"])
def test_every_role_can_list(client, fake_db, role):
    _seed_user(fake_db, role=role)
    _seed_alert(fake_db)
    _login(client)
    assert client.get("/api/fire-alerts/1/verifications").status_code == 200


# ---- RBAC: submit -- admin/operator/field_officer allowed, viewer denied ----


@pytest.mark.parametrize("role", ["admin", "operator", "field_officer"])
def test_submit_allowed_roles(client, fake_db, role):
    _seed_user(fake_db, role=role)
    _seed_alert(fake_db)
    _login(client)
    response = client.post(
        "/api/fire-alerts/1/verifications", json=SUBMIT_BODY, headers=_csrf_headers(client)
    )
    assert response.status_code == 201


def test_submit_denied_for_viewer(client, fake_db):
    _seed_user(fake_db, role="viewer")
    _seed_alert(fake_db)
    _login(client)
    response = client.post(
        "/api/fire-alerts/1/verifications", json=SUBMIT_BODY, headers=_csrf_headers(client)
    )
    assert response.status_code == 403


# ---- RBAC: approve/reject -- admin/operator allowed, field_officer/viewer denied ----


@pytest.mark.parametrize("role", ["admin", "operator"])
def test_approve_allowed_roles(client, fake_db, role):
    _seed_user(fake_db, role=role)
    _seed_alert(fake_db)
    _seed_verification(fake_db)
    _login(client)
    response = client.post(
        "/api/fire-alerts/1/verifications/1/approve", json={}, headers=_csrf_headers(client)
    )
    assert response.status_code == 200


@pytest.mark.parametrize("role", ["field_officer", "viewer"])
def test_approve_denied_roles(client, fake_db, role):
    _seed_user(fake_db, role=role)
    _seed_alert(fake_db)
    _seed_verification(fake_db)
    _login(client)
    response = client.post(
        "/api/fire-alerts/1/verifications/1/approve", json={}, headers=_csrf_headers(client)
    )
    assert response.status_code == 403


@pytest.mark.parametrize("role", ["field_officer", "viewer"])
def test_reject_denied_roles(client, fake_db, role):
    _seed_user(fake_db, role=role)
    _seed_alert(fake_db)
    _seed_verification(fake_db)
    _login(client)
    response = client.post(
        "/api/fire-alerts/1/verifications/1/reject",
        json={"review_note": "no evidence"},
        headers=_csrf_headers(client),
    )
    assert response.status_code == 403


# ---- CSRF ---------------------------------------------------------------


def test_submit_without_csrf_header_is_rejected(client, fake_db):
    _seed_user(fake_db, role="admin")
    _seed_alert(fake_db)
    _login(client)
    response = client.post("/api/fire-alerts/1/verifications", json=SUBMIT_BODY)
    assert response.status_code == 403


def test_approve_without_csrf_header_is_rejected(client, fake_db):
    _seed_user(fake_db, role="admin")
    _seed_alert(fake_db)
    _seed_verification(fake_db)
    _login(client)
    response = client.post("/api/fire-alerts/1/verifications/1/approve", json={})
    assert response.status_code == 403


def test_reject_without_csrf_header_is_rejected(client, fake_db):
    _seed_user(fake_db, role="admin")
    _seed_alert(fake_db)
    _seed_verification(fake_db)
    _login(client)
    response = client.post(
        "/api/fire-alerts/1/verifications/1/reject", json={"review_note": "no evidence"}
    )
    assert response.status_code == 403


def test_get_never_requires_csrf(client, fake_db):
    _seed_user(fake_db, role="viewer")
    _seed_alert(fake_db)
    _login(client)
    response = client.get("/api/fire-alerts/1/verifications")
    assert response.status_code == 200


# ---- response shape -----------------------------------------------------


def test_submit_response_has_exactly_the_documented_fields(client, fake_db):
    _seed_user(fake_db, role="admin")
    _seed_alert(fake_db)
    _login(client)
    body = client.post(
        "/api/fire-alerts/1/verifications", json=SUBMIT_BODY, headers=_csrf_headers(client)
    ).json()
    assert set(body.keys()) == {
        "verification_id",
        "alert_id",
        "outcome",
        "observation_method",
        "observed_at_utc",
        "verification_note",
        "review_status",
        "submitted_by",
        "submitted_at",
        "reviewed_by",
        "reviewed_at",
        "review_note",
        "training_label_eligible",
        "training_label",
        "created_at",
        "updated_at",
    }
    assert body["review_status"] == "pending_review"
    assert body["training_label_eligible"] is False
    assert body["training_label"] is None


def test_approve_confirmed_fire_yields_positive_training_label(client, fake_db):
    _seed_user(fake_db, role="admin")
    _seed_alert(fake_db)
    _seed_verification(fake_db, outcome="confirmed_fire")
    _login(client)
    body = client.post(
        "/api/fire-alerts/1/verifications/1/approve", json={}, headers=_csrf_headers(client)
    ).json()
    assert body["review_status"] == "approved"
    assert body["training_label_eligible"] is True
    assert body["training_label"] == "positive"


def test_approve_no_fire_yields_negative_training_label(client, fake_db):
    _seed_user(fake_db, role="admin")
    _seed_alert(fake_db)
    _seed_verification(fake_db, outcome="no_fire")
    _login(client)
    body = client.post(
        "/api/fire-alerts/1/verifications/1/approve", json={}, headers=_csrf_headers(client)
    ).json()
    assert body["training_label_eligible"] is True
    assert body["training_label"] == "negative"


def test_approve_inconclusive_is_not_training_eligible(client, fake_db):
    _seed_user(fake_db, role="admin")
    _seed_alert(fake_db)
    _seed_verification(fake_db, outcome="inconclusive")
    _login(client)
    body = client.post(
        "/api/fire-alerts/1/verifications/1/approve", json={}, headers=_csrf_headers(client)
    ).json()
    assert body["training_label_eligible"] is False
    assert body["training_label"] is None


def test_rejected_verification_is_not_training_eligible(client, fake_db):
    _seed_user(fake_db, role="admin")
    _seed_alert(fake_db)
    _seed_verification(fake_db, outcome="confirmed_fire")
    _login(client)
    body = client.post(
        "/api/fire-alerts/1/verifications/1/reject",
        json={"review_note": "no evidence"},
        headers=_csrf_headers(client),
    ).json()
    assert body["review_status"] == "rejected"
    assert body["training_label_eligible"] is False
    assert body["training_label"] is None


# ---- error contract: 404 -----------------------------------------------


def test_list_returns_404_for_missing_alert(client, fake_db):
    _seed_user(fake_db, role="admin")
    _login(client)
    assert client.get("/api/fire-alerts/999/verifications").status_code == 404


def test_submit_returns_404_for_missing_alert(client, fake_db):
    _seed_user(fake_db, role="admin")
    _login(client)
    response = client.post(
        "/api/fire-alerts/999/verifications", json=SUBMIT_BODY, headers=_csrf_headers(client)
    )
    assert response.status_code == 404


def test_approve_returns_404_for_missing_verification(client, fake_db):
    _seed_user(fake_db, role="admin")
    _seed_alert(fake_db)
    _login(client)
    response = client.post(
        "/api/fire-alerts/1/verifications/999/approve", json={}, headers=_csrf_headers(client)
    )
    assert response.status_code == 404


def test_approve_returns_404_when_verification_belongs_to_a_different_alert(client, fake_db):
    _seed_user(fake_db, role="admin")
    _seed_alert(fake_db, alert_id=1)
    _seed_alert(fake_db, alert_id=2)
    _seed_verification(fake_db, verification_id=1, alert_id=2)
    _login(client)
    response = client.post(
        "/api/fire-alerts/1/verifications/1/approve", json={}, headers=_csrf_headers(client)
    )
    assert response.status_code == 404


# ---- error contract: 409 -----------------------------------------------


def test_submit_returns_409_when_a_pending_verification_already_exists(client, fake_db):
    _seed_user(fake_db, role="admin")
    _seed_alert(fake_db)
    _seed_verification(fake_db, review_status="pending_review")
    _login(client)
    response = client.post(
        "/api/fire-alerts/1/verifications", json=SUBMIT_BODY, headers=_csrf_headers(client)
    )
    assert response.status_code == 409


def test_submit_returns_409_when_an_approved_verification_already_exists(client, fake_db):
    _seed_user(fake_db, role="admin")
    _seed_alert(fake_db)
    _seed_verification(
        fake_db,
        review_status="approved",
        reviewed_by=1,
        reviewed_at=datetime(2026, 7, 29, 9, 0, 0),
    )
    _login(client)
    response = client.post(
        "/api/fire-alerts/1/verifications", json=SUBMIT_BODY, headers=_csrf_headers(client)
    )
    assert response.status_code == 409


def test_submit_succeeds_after_a_rejected_verification(client, fake_db):
    _seed_user(fake_db, role="admin")
    _seed_alert(fake_db)
    _seed_verification(
        fake_db,
        review_status="rejected",
        reviewed_by=1,
        reviewed_at=datetime(2026, 7, 29, 9, 0, 0),
        review_note="no evidence",
    )
    _login(client)
    response = client.post(
        "/api/fire-alerts/1/verifications", json=SUBMIT_BODY, headers=_csrf_headers(client)
    )
    assert response.status_code == 201


def test_reviewing_an_already_approved_verification_returns_409(client, fake_db):
    _seed_user(fake_db, role="admin")
    _seed_alert(fake_db)
    _seed_verification(
        fake_db,
        review_status="approved",
        reviewed_by=1,
        reviewed_at=datetime(2026, 7, 29, 9, 0, 0),
    )
    _login(client)
    response = client.post(
        "/api/fire-alerts/1/verifications/1/approve", json={}, headers=_csrf_headers(client)
    )
    assert response.status_code == 409


def test_reviewing_an_already_rejected_verification_returns_409(client, fake_db):
    _seed_user(fake_db, role="admin")
    _seed_alert(fake_db)
    _seed_verification(
        fake_db,
        review_status="rejected",
        reviewed_by=1,
        reviewed_at=datetime(2026, 7, 29, 9, 0, 0),
        review_note="no evidence",
    )
    _login(client)
    response = client.post(
        "/api/fire-alerts/1/verifications/1/reject",
        json={"review_note": "still no evidence"},
        headers=_csrf_headers(client),
    )
    assert response.status_code == 409


# ---- error contract: 422 -----------------------------------------------


def test_submit_invalid_outcome_returns_422(client, fake_db):
    _seed_user(fake_db, role="admin")
    _seed_alert(fake_db)
    _login(client)
    body = {**SUBMIT_BODY, "outcome": "not-a-real-outcome"}
    response = client.post("/api/fire-alerts/1/verifications", json=body, headers=_csrf_headers(client))
    assert response.status_code == 422


def test_submit_invalid_observation_method_returns_422(client, fake_db):
    _seed_user(fake_db, role="admin")
    _seed_alert(fake_db)
    _login(client)
    body = {**SUBMIT_BODY, "observation_method": "not-a-real-method"}
    response = client.post("/api/fire-alerts/1/verifications", json=body, headers=_csrf_headers(client))
    assert response.status_code == 422


def test_reject_without_review_note_returns_422(client, fake_db):
    _seed_user(fake_db, role="admin")
    _seed_alert(fake_db)
    _seed_verification(fake_db)
    _login(client)
    response = client.post(
        "/api/fire-alerts/1/verifications/1/reject", json={}, headers=_csrf_headers(client)
    )
    assert response.status_code == 422


def test_reject_with_blank_review_note_returns_422(client, fake_db):
    _seed_user(fake_db, role="admin")
    _seed_alert(fake_db)
    _seed_verification(fake_db)
    _login(client)
    response = client.post(
        "/api/fire-alerts/1/verifications/1/reject",
        json={"review_note": "   "},
        headers=_csrf_headers(client),
    )
    assert response.status_code == 422


# ---- error contract: 503 -----------------------------------------------


def test_submit_returns_503_on_persistence_failure(client, fake_db):
    from sqlalchemy.exc import SQLAlchemyError

    _seed_user(fake_db, role="admin")
    _seed_alert(fake_db)
    _login(client)
    fake_db.force_error_on_flush = SQLAlchemyError("simulated database failure")
    response = client.post(
        "/api/fire-alerts/1/verifications", json=SUBMIT_BODY, headers=_csrf_headers(client)
    )
    assert response.status_code == 503
    assert "simulated" not in response.text


# ---- audit behavior -------------------------------------------------------


def test_submit_creates_exactly_one_audit_row(client, fake_db):
    _seed_user(fake_db, role="admin")
    _seed_alert(fake_db)
    _login(client)
    client.post("/api/fire-alerts/1/verifications", json=SUBMIT_BODY, headers=_csrf_headers(client))
    actions = [log.action for log in fake_db._audit_logs.values()]
    assert actions.count("fire_alert_verification.submitted") == 1


def test_approve_creates_exactly_one_audit_row(client, fake_db):
    _seed_user(fake_db, role="admin")
    _seed_alert(fake_db)
    _seed_verification(fake_db)
    _login(client)
    client.post("/api/fire-alerts/1/verifications/1/approve", json={}, headers=_csrf_headers(client))
    actions = [log.action for log in fake_db._audit_logs.values()]
    assert actions.count("fire_alert_verification.approved") == 1


def test_reject_creates_exactly_one_audit_row(client, fake_db):
    _seed_user(fake_db, role="admin")
    _seed_alert(fake_db)
    _seed_verification(fake_db)
    _login(client)
    client.post(
        "/api/fire-alerts/1/verifications/1/reject",
        json={"review_note": "no evidence"},
        headers=_csrf_headers(client),
    )
    actions = [log.action for log in fake_db._audit_logs.values()]
    assert actions.count("fire_alert_verification.rejected") == 1


def test_failed_submission_leaves_no_audit_row(client, fake_db):
    _seed_user(fake_db, role="admin")
    _seed_alert(fake_db)
    _seed_verification(fake_db, review_status="pending_review")
    _login(client)
    client.post("/api/fire-alerts/1/verifications", json=SUBMIT_BODY, headers=_csrf_headers(client))
    actions = [log.action for log in fake_db._audit_logs.values()]
    assert actions.count("fire_alert_verification.submitted") == 0


def test_audit_metadata_never_contains_notes(client, fake_db):
    _seed_user(fake_db, role="admin")
    _seed_alert(fake_db)
    _login(client)
    client.post("/api/fire-alerts/1/verifications", json=SUBMIT_BODY, headers=_csrf_headers(client))
    for log in fake_db._audit_logs.values():
        if log.action != "fire_alert_verification.submitted":
            continue
        assert "smoke visible on ridge" not in str(log.metadata_json)


# ---- safety: never leaks secrets/ORM/exceptions -----------------------------


def test_response_never_contains_forbidden_fields(client, fake_db):
    _seed_user(fake_db, role="admin")
    _seed_alert(fake_db)
    _login(client)
    response = client.post(
        "/api/fire-alerts/1/verifications", json=SUBMIT_BODY, headers=_csrf_headers(client)
    )
    body_text = response.text
    for forbidden in (
        "DATABASE_URL",
        "password",
        "secret",
        "Traceback",
        "mysql+pymysql",
        "<app.models",
        "csrf",
    ):
        assert forbidden not in body_text


# ---- no fire_alert.alert_status mutation ----------------------------------


def test_submit_never_changes_alert_status(client, fake_db):
    _seed_user(fake_db, role="admin")
    _seed_alert(fake_db)
    _login(client)
    client.post("/api/fire-alerts/1/verifications", json=SUBMIT_BODY, headers=_csrf_headers(client))
    assert fake_db._alerts[1].alert_status == "open"


def test_approve_never_changes_alert_status(client, fake_db):
    _seed_user(fake_db, role="admin")
    _seed_alert(fake_db)
    _seed_verification(fake_db)
    _login(client)
    client.post("/api/fire-alerts/1/verifications/1/approve", json={}, headers=_csrf_headers(client))
    assert fake_db._alerts[1].alert_status == "open"
    assert fake_db._alerts[1].acknowledged_at is None
    assert fake_db._alerts[1].resolved_at is None


def test_reject_never_changes_alert_status(client, fake_db):
    _seed_user(fake_db, role="admin")
    _seed_alert(fake_db)
    _seed_verification(fake_db)
    _login(client)
    client.post(
        "/api/fire-alerts/1/verifications/1/reject",
        json={"review_note": "no evidence"},
        headers=_csrf_headers(client),
    )
    assert fake_db._alerts[1].alert_status == "open"


# ---- route registration ------------------------------------------------------


def test_routes_registered_exactly_once():
    # Each (path, method) pair -- not each path -- must appear exactly
    # once: GET and POST on /verifications are legitimately two separate
    # APIRoute objects sharing one path, exactly like every other
    # resource in this router (e.g. GET/POST on /fire-alerts itself).
    expected_path_methods = {
        ("/api/fire-alerts/{alert_id}/verifications", "GET"),
        ("/api/fire-alerts/{alert_id}/verifications", "POST"),
        ("/api/fire-alerts/{alert_id}/verifications/{verification_id}/approve", "POST"),
        ("/api/fire-alerts/{alert_id}/verifications/{verification_id}/reject", "POST"),
    }
    for path, method in expected_path_methods:
        matching = [
            route
            for route in app.routes
            if getattr(route, "path", None) == path and method in getattr(route, "methods", set())
        ]
        assert len(matching) == 1, (path, method)


def test_list_and_submit_share_the_same_path_with_exactly_two_methods():
    matching = [
        route
        for route in app.routes
        if getattr(route, "path", None) == "/api/fire-alerts/{alert_id}/verifications"
    ]
    assert len(matching) == 2
    all_methods = {method for route in matching for method in route.methods} - {"HEAD"}
    assert all_methods == {"GET", "POST"}
