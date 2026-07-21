from datetime import datetime, timedelta

import pytest
from sqlalchemy.exc import IntegrityError, OperationalError

from app.core.config import Settings
from app.core.security import (
    AuthenticationError,
    AuthPersistenceError,
    CsrfValidationError,
    GENERIC_AUTH_FAILURE_MESSAGE,
    hash_password,
    hash_token,
    now_naive_utc,
)
from app.models.audit_log import AuditLog
from app.models.user import AppUser
from app.models.user_session import UserSession
from app.repositories.session_repository import SessionRepository
from app.repositories.user_repository import UserRepository
from app.services.audit_service import (
    AUDIT_ACTION_LOGIN_FAILURE,
    AUDIT_ACTION_LOGIN_SUCCESS,
    AUDIT_ACTION_LOGOUT_SUCCESS,
    AUDIT_RESULT_FAILURE,
    AUDIT_RESULT_SUCCESS,
    RESOURCE_TYPE_APP_USER,
    RESOURCE_TYPE_USER_SESSION,
    build_audit_context,
)
from app.services.auth_service import AuthService

# ---- Service tests only. FakeSession is a lightweight, purpose-built
# in-memory stand-in for sqlalchemy.orm.Session -- no real engine, no real
# database connection, no SQLite, no MySQL, no Docker, no network access
# anywhere in this file.

DUMMY_PASSWORD = "correct-horse-battery-staple-12"


def _audit_context():
    return build_audit_context(
        request_id=None,
        http_method="POST",
        route="/api/auth/login",
        source_ip="127.0.0.1",
        user_agent="pytest-agent",
    )


class FakeSession:
    def __init__(self) -> None:
        self.commit_count = 0
        self.rollback_count = 0
        self._pending: list = []
        self._users: dict[int, AppUser] = {}
        self._sessions: dict[int, UserSession] = {}
        self._audit_logs: dict[int, AuditLog] = {}
        self._committed_users: dict[int, AppUser] = {}
        self._committed_sessions: dict[int, UserSession] = {}
        self._committed_audit_logs: dict[int, AuditLog] = {}
        self._next_user_id = 1
        self._next_session_id = 1
        self._next_audit_log_id = 1
        self.force_error_on_next_flush: Exception | None = None

    def add(self, obj) -> None:
        self._pending.append(obj)

    def flush(self) -> None:
        for obj in list(self._pending):
            if self.force_error_on_next_flush is not None:
                error = self.force_error_on_next_flush
                self.force_error_on_next_flush = None
                self._pending.remove(obj)
                raise error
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
        raise NotImplementedError

    def commit(self) -> None:
        self.commit_count += 1
        self._committed_users = dict(self._users)
        self._committed_sessions = dict(self._sessions)
        self._committed_audit_logs = dict(self._audit_logs)

    def rollback(self) -> None:
        self.rollback_count += 1
        self._pending.clear()
        self._users = dict(self._committed_users)
        self._sessions = dict(self._committed_sessions)
        self._audit_logs = dict(self._committed_audit_logs)


def _service(settings: Settings | None = None) -> tuple[AuthService, FakeSession]:
    session_store = FakeSession()
    repository_users = UserRepository(session_store)
    repository_sessions = SessionRepository(session_store)
    service = AuthService(
        session_store,
        settings=settings or Settings(),
        user_repository=repository_users,
        session_repository=repository_sessions,
    )
    return service, session_store


def _seed_user(session_store: FakeSession, **overrides) -> AppUser:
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
    session_store.add(user)
    session_store.flush()
    return user


# ---- login: success ---------------------------------------------------------


def test_successful_login_creates_a_session():
    service, session_store = _service()
    _seed_user(session_store)

    result = service.login(
        username="officer.somchai",
        password=DUMMY_PASSWORD,
        user_agent="pytest-agent",
        ip_address="127.0.0.1",
        audit_context=_audit_context(),
    )

    assert result.user.username == "officer.somchai"
    assert len(result.raw_session_token) > 0
    assert len(result.raw_csrf_token) > 0
    assert len(session_store._sessions) == 1


def test_successful_login_only_persists_token_hashes_not_raw_tokens():
    service, session_store = _service()
    _seed_user(session_store)

    result = service.login(
        username="officer.somchai",
        password=DUMMY_PASSWORD,
        user_agent=None,
        ip_address=None,
        audit_context=_audit_context(),
    )

    (stored_session,) = session_store._sessions.values()
    assert stored_session.session_token_hash == hash_token(result.raw_session_token)
    assert stored_session.csrf_token_hash == hash_token(result.raw_csrf_token)
    assert stored_session.session_token_hash != result.raw_session_token
    assert stored_session.csrf_token_hash != result.raw_csrf_token


def test_login_username_normalization_matches_stored_username():
    service, session_store = _service()
    _seed_user(session_store, username="officer.somchai")

    result = service.login(
        username="  Officer.Somchai  ",
        password=DUMMY_PASSWORD,
        user_agent=None,
        ip_address=None,
        audit_context=_audit_context(),
    )

    assert result.user.username == "officer.somchai"


def test_session_expiry_is_exactly_configured_hours_from_now():
    service, session_store = _service(settings=Settings(AUTH_SESSION_HOURS=12))
    _seed_user(session_store)

    before = now_naive_utc()
    result = service.login(
        username="officer.somchai",
        password=DUMMY_PASSWORD,
        user_agent=None,
        ip_address=None,
        audit_context=_audit_context(),
    )
    after = now_naive_utc()

    assert before + timedelta(hours=12) <= result.expires_at <= after + timedelta(hours=12)


def test_successful_login_resets_failed_login_state():
    service, session_store = _service()
    user = _seed_user(session_store, failed_login_count=4, locked_until=None)

    service.login(
        username="officer.somchai",
        password=DUMMY_PASSWORD,
        user_agent=None,
        ip_address=None,
        audit_context=_audit_context(),
    )

    assert user.failed_login_count == 0
    assert user.locked_until is None


def test_login_captures_truncated_user_agent_and_ip_address():
    service, session_store = _service()
    _seed_user(session_store)

    service.login(
        username="officer.somchai",
        password=DUMMY_PASSWORD,
        user_agent="x" * 500,
        ip_address="203.0.113.5",
        audit_context=_audit_context(),
    )

    (stored_session,) = session_store._sessions.values()
    assert len(stored_session.user_agent) == 255
    assert stored_session.ip_address == "203.0.113.5"


# ---- login: generic failure for every rejection case -----------------------


def test_login_rejects_nonexistent_username():
    service, session_store = _service()

    with pytest.raises(AuthenticationError) as excinfo:
        service.login(
            username="nobody",
            password=DUMMY_PASSWORD,
            user_agent=None,
            ip_address=None,
            audit_context=_audit_context(),
        )

    assert str(excinfo.value) == GENERIC_AUTH_FAILURE_MESSAGE


def test_login_rejects_wrong_password():
    service, session_store = _service()
    _seed_user(session_store)

    with pytest.raises(AuthenticationError) as excinfo:
        service.login(
            username="officer.somchai",
            password="wrong-password",
            user_agent=None,
            ip_address=None,
            audit_context=_audit_context(),
        )

    assert str(excinfo.value) == GENERIC_AUTH_FAILURE_MESSAGE


def test_login_rejects_inactive_account():
    service, session_store = _service()
    _seed_user(session_store, is_active=False)

    with pytest.raises(AuthenticationError) as excinfo:
        service.login(
            username="officer.somchai",
            password=DUMMY_PASSWORD,
            user_agent=None,
            ip_address=None,
            audit_context=_audit_context(),
        )

    assert str(excinfo.value) == GENERIC_AUTH_FAILURE_MESSAGE


def test_login_rejects_locked_account():
    service, session_store = _service()
    _seed_user(session_store, locked_until=now_naive_utc() + timedelta(minutes=15))

    with pytest.raises(AuthenticationError) as excinfo:
        service.login(
            username="officer.somchai",
            password=DUMMY_PASSWORD,
            user_agent=None,
            ip_address=None,
            audit_context=_audit_context(),
        )

    assert str(excinfo.value) == GENERIC_AUTH_FAILURE_MESSAGE


def test_all_rejection_cases_raise_the_same_exception_type_and_message():
    service, session_store = _service()
    _seed_user(session_store, username="active.user")
    _seed_user(session_store, username="inactive.user", is_active=False)
    _seed_user(
        session_store,
        username="locked.user",
        locked_until=now_naive_utc() + timedelta(minutes=15),
    )

    scenarios = [
        ("nobody", DUMMY_PASSWORD),
        ("active.user", "wrong-password"),
        ("inactive.user", DUMMY_PASSWORD),
        ("locked.user", DUMMY_PASSWORD),
    ]

    messages = set()
    for username, password in scenarios:
        with pytest.raises(AuthenticationError) as excinfo:
            service.login(
                username=username,
                password=password,
                user_agent=None,
                ip_address=None,
                audit_context=_audit_context(),
            )
        messages.add(str(excinfo.value))

    assert messages == {GENERIC_AUTH_FAILURE_MESSAGE}


def test_inactive_account_login_does_not_increment_failed_login_count():
    # The account is rejected after password verification but before the
    # failed-attempt counter is ever touched, so failed_login_count must
    # stay untouched regardless of whether the supplied password was
    # actually correct.
    service, session_store = _service()
    user = _seed_user(session_store, is_active=False)

    with pytest.raises(AuthenticationError):
        service.login(
            username="officer.somchai",
            password="wrong-password",
            user_agent=None,
            ip_address=None,
            audit_context=_audit_context(),
        )

    assert user.failed_login_count == 0


# ---- timing side channel: exactly one Argon2 verification per attempt ------
#
# These tests spy on (wrap, never replace the real behavior of)
# app.services.auth_service.verify_password and
# app.services.auth_service.perform_dummy_password_verification -- the two
# names AuthService actually calls -- and assert *call counts*, never
# wall-clock timing. A nonexistent username must hit the dummy-hash path
# exactly once; every other case where a user row was found (wrong
# password, inactive, locked, or a successful login) must hit the real
# verify_password() path exactly once, with the dummy path never touched.
# Adding audit-row writes to every failure branch (Phase 2.4c) keeps this
# uniform across all four rejection paths -- see auth_service.py's login().


def _install_verification_spies(monkeypatch):
    import app.services.auth_service as auth_service_module
    from app.core import security as security_module

    real_verify_password = security_module.verify_password
    real_perform_dummy_password_verification = security_module.perform_dummy_password_verification

    call_counts = {"verify_password": 0, "perform_dummy_password_verification": 0}

    def spy_verify_password(password, password_hash):
        call_counts["verify_password"] += 1
        return real_verify_password(password, password_hash)

    def spy_perform_dummy_password_verification():
        call_counts["perform_dummy_password_verification"] += 1
        return real_perform_dummy_password_verification()

    monkeypatch.setattr(auth_service_module, "verify_password", spy_verify_password)
    monkeypatch.setattr(
        auth_service_module,
        "perform_dummy_password_verification",
        spy_perform_dummy_password_verification,
    )
    return call_counts


def test_nonexistent_username_verifies_against_dummy_hash_exactly_once(monkeypatch):
    service, session_store = _service()
    call_counts = _install_verification_spies(monkeypatch)

    with pytest.raises(AuthenticationError):
        service.login(
            username="nobody",
            password=DUMMY_PASSWORD,
            user_agent=None,
            ip_address=None,
            audit_context=_audit_context(),
        )

    assert call_counts["perform_dummy_password_verification"] == 1
    assert call_counts["verify_password"] == 0


def test_incorrect_password_on_active_account_verifies_real_hash_exactly_once(monkeypatch):
    service, session_store = _service()
    _seed_user(session_store)
    call_counts = _install_verification_spies(monkeypatch)

    with pytest.raises(AuthenticationError):
        service.login(
            username="officer.somchai",
            password="wrong-password",
            user_agent=None,
            ip_address=None,
            audit_context=_audit_context(),
        )

    assert call_counts["verify_password"] == 1
    assert call_counts["perform_dummy_password_verification"] == 0


def test_inactive_account_verifies_real_hash_exactly_once_before_rejection(monkeypatch):
    service, session_store = _service()
    _seed_user(session_store, is_active=False)
    call_counts = _install_verification_spies(monkeypatch)

    with pytest.raises(AuthenticationError):
        service.login(
            username="officer.somchai",
            password=DUMMY_PASSWORD,
            user_agent=None,
            ip_address=None,
            audit_context=_audit_context(),
        )

    assert call_counts["verify_password"] == 1
    assert call_counts["perform_dummy_password_verification"] == 0


def test_locked_account_verifies_real_hash_exactly_once_before_rejection(monkeypatch):
    service, session_store = _service()
    _seed_user(session_store, locked_until=now_naive_utc() + timedelta(minutes=15))
    call_counts = _install_verification_spies(monkeypatch)

    with pytest.raises(AuthenticationError):
        service.login(
            username="officer.somchai",
            password=DUMMY_PASSWORD,
            user_agent=None,
            ip_address=None,
            audit_context=_audit_context(),
        )

    assert call_counts["verify_password"] == 1
    assert call_counts["perform_dummy_password_verification"] == 0


def test_successful_login_verifies_real_hash_exactly_once(monkeypatch):
    service, session_store = _service()
    _seed_user(session_store)
    call_counts = _install_verification_spies(monkeypatch)

    service.login(
        username="officer.somchai",
        password=DUMMY_PASSWORD,
        user_agent=None,
        ip_address=None,
        audit_context=_audit_context(),
    )

    assert call_counts["verify_password"] == 1
    assert call_counts["perform_dummy_password_verification"] == 0


def test_inactive_account_with_correct_password_is_still_rejected():
    service, session_store = _service()
    _seed_user(session_store, is_active=False)

    with pytest.raises(AuthenticationError) as excinfo:
        service.login(
            username="officer.somchai",
            password=DUMMY_PASSWORD,
            user_agent=None,
            ip_address=None,
            audit_context=_audit_context(),
        )

    assert str(excinfo.value) == GENERIC_AUTH_FAILURE_MESSAGE


def test_locked_account_with_correct_password_is_still_rejected():
    service, session_store = _service()
    _seed_user(session_store, locked_until=now_naive_utc() + timedelta(minutes=15))

    with pytest.raises(AuthenticationError) as excinfo:
        service.login(
            username="officer.somchai",
            password=DUMMY_PASSWORD,
            user_agent=None,
            ip_address=None,
            audit_context=_audit_context(),
        )

    assert str(excinfo.value) == GENERIC_AUTH_FAILURE_MESSAGE


# ---- failed-login counting and lockout --------------------------------------


def test_wrong_password_increments_failed_login_count_for_active_account():
    service, session_store = _service()
    user = _seed_user(session_store)

    with pytest.raises(AuthenticationError):
        service.login(
            username="officer.somchai",
            password="wrong-password",
            user_agent=None,
            ip_address=None,
            audit_context=_audit_context(),
        )

    assert user.failed_login_count == 1
    assert user.locked_until is None


def test_fifth_consecutive_failure_locks_the_account_for_fifteen_minutes():
    settings = Settings(AUTH_MAX_FAILED_ATTEMPTS=5, AUTH_LOCKOUT_MINUTES=15)
    service, session_store = _service(settings=settings)
    user = _seed_user(session_store)

    for _ in range(4):
        with pytest.raises(AuthenticationError):
            service.login(
                username="officer.somchai",
                password="wrong-password",
                user_agent=None,
                ip_address=None,
                audit_context=_audit_context(),
            )
    assert user.locked_until is None  # not yet locked after 4 failures

    before = now_naive_utc()
    with pytest.raises(AuthenticationError):
        service.login(
            username="officer.somchai",
            password="wrong-password",
            user_agent=None,
            ip_address=None,
            audit_context=_audit_context(),
        )
    after = now_naive_utc()

    assert user.failed_login_count == 5
    assert user.locked_until is not None
    assert before + timedelta(minutes=15) <= user.locked_until <= after + timedelta(minutes=15)


def test_lockout_is_not_extended_by_attempts_made_while_already_locked():
    service, session_store = _service()
    locked_until = now_naive_utc() + timedelta(minutes=15)
    user = _seed_user(session_store, failed_login_count=5, locked_until=locked_until)

    with pytest.raises(AuthenticationError):
        service.login(
            username="officer.somchai",
            password=DUMMY_PASSWORD,
            user_agent=None,
            ip_address=None,
            audit_context=_audit_context(),
        )

    # Rejected at the lock check, before ever reaching the failure-
    # counting logic -- the lock's expiry is untouched.
    assert user.locked_until == locked_until
    assert user.failed_login_count == 5


# ---- session validation ------------------------------------------------------


def test_get_current_user_rejects_missing_cookie():
    service, session_store = _service()

    with pytest.raises(AuthenticationError):
        service.get_current_user(raw_session_token=None)


def test_get_current_user_rejects_unknown_token():
    service, session_store = _service()

    with pytest.raises(AuthenticationError):
        service.get_current_user(raw_session_token="unknown-token")


def test_get_current_user_rejects_expired_session():
    service, session_store = _service()
    user = _seed_user(session_store)
    raw_token = "raw-session-token"
    session_store.add(
        UserSession(
            user_id=user.user_id,
            session_token_hash=hash_token(raw_token),
            csrf_token_hash=hash_token("raw-csrf-token"),
            expires_at=now_naive_utc() - timedelta(minutes=1),
        )
    )
    session_store.flush()

    with pytest.raises(AuthenticationError):
        service.get_current_user(raw_session_token=raw_token)


def test_get_current_user_rejects_revoked_session():
    service, session_store = _service()
    user = _seed_user(session_store)
    raw_token = "raw-session-token"
    session_store.add(
        UserSession(
            user_id=user.user_id,
            session_token_hash=hash_token(raw_token),
            csrf_token_hash=hash_token("raw-csrf-token"),
            expires_at=now_naive_utc() + timedelta(hours=12),
            revoked_at=now_naive_utc(),
        )
    )
    session_store.flush()

    with pytest.raises(AuthenticationError):
        service.get_current_user(raw_session_token=raw_token)


def test_get_current_user_rejects_session_of_inactive_user():
    service, session_store = _service()
    user = _seed_user(session_store, is_active=True)
    raw_token = "raw-session-token"
    session_store.add(
        UserSession(
            user_id=user.user_id,
            session_token_hash=hash_token(raw_token),
            csrf_token_hash=hash_token("raw-csrf-token"),
            expires_at=now_naive_utc() + timedelta(hours=12),
        )
    )
    session_store.flush()
    user.is_active = False

    with pytest.raises(AuthenticationError):
        service.get_current_user(raw_session_token=raw_token)


def test_get_current_user_returns_user_for_valid_session():
    service, session_store = _service()
    _seed_user(session_store)
    result = service.login(
        username="officer.somchai",
        password=DUMMY_PASSWORD,
        user_agent=None,
        ip_address=None,
        audit_context=_audit_context(),
    )

    user = service.get_current_user(raw_session_token=result.raw_session_token)

    assert user.username == "officer.somchai"


def test_touching_last_seen_does_not_change_expires_at():
    service, session_store = _service()
    _seed_user(session_store)
    result = service.login(
        username="officer.somchai",
        password=DUMMY_PASSWORD,
        user_agent=None,
        ip_address=None,
        audit_context=_audit_context(),
    )
    original_expiry = result.expires_at

    service.get_current_user(raw_session_token=result.raw_session_token)

    (stored_session,) = session_store._sessions.values()
    assert stored_session.last_seen_at is not None
    assert stored_session.expires_at == original_expiry


# ---- logout -------------------------------------------------------------------


def test_logout_revokes_the_session():
    service, session_store = _service()
    _seed_user(session_store)
    result = service.login(
        username="officer.somchai",
        password=DUMMY_PASSWORD,
        user_agent=None,
        ip_address=None,
        audit_context=_audit_context(),
    )

    service.logout(
        raw_session_token=result.raw_session_token,
        csrf_cookie=result.raw_csrf_token,
        csrf_header=result.raw_csrf_token,
        audit_context=_audit_context(),
    )

    (stored_session,) = session_store._sessions.values()
    assert stored_session.revoked_at is not None


def test_session_fails_immediately_after_logout():
    service, session_store = _service()
    _seed_user(session_store)
    result = service.login(
        username="officer.somchai",
        password=DUMMY_PASSWORD,
        user_agent=None,
        ip_address=None,
        audit_context=_audit_context(),
    )
    service.logout(
        raw_session_token=result.raw_session_token,
        csrf_cookie=result.raw_csrf_token,
        csrf_header=result.raw_csrf_token,
        audit_context=_audit_context(),
    )

    with pytest.raises(AuthenticationError):
        service.get_current_user(raw_session_token=result.raw_session_token)


def test_logout_requires_a_valid_session():
    service, session_store = _service()

    with pytest.raises(AuthenticationError):
        service.logout(
            raw_session_token=None,
            csrf_cookie="x",
            csrf_header="x",
            audit_context=_audit_context(),
        )


def test_logout_rejects_missing_csrf_cookie():
    service, session_store = _service()
    _seed_user(session_store)
    result = service.login(
        username="officer.somchai",
        password=DUMMY_PASSWORD,
        user_agent=None,
        ip_address=None,
        audit_context=_audit_context(),
    )

    with pytest.raises(CsrfValidationError):
        service.logout(
            raw_session_token=result.raw_session_token,
            csrf_cookie=None,
            csrf_header=result.raw_csrf_token,
            audit_context=_audit_context(),
        )


def test_logout_rejects_missing_csrf_header():
    service, session_store = _service()
    _seed_user(session_store)
    result = service.login(
        username="officer.somchai",
        password=DUMMY_PASSWORD,
        user_agent=None,
        ip_address=None,
        audit_context=_audit_context(),
    )

    with pytest.raises(CsrfValidationError):
        service.logout(
            raw_session_token=result.raw_session_token,
            csrf_cookie=result.raw_csrf_token,
            csrf_header=None,
            audit_context=_audit_context(),
        )


def test_logout_rejects_mismatched_csrf_cookie_and_header():
    service, session_store = _service()
    _seed_user(session_store)
    result = service.login(
        username="officer.somchai",
        password=DUMMY_PASSWORD,
        user_agent=None,
        ip_address=None,
        audit_context=_audit_context(),
    )

    with pytest.raises(CsrfValidationError):
        service.logout(
            raw_session_token=result.raw_session_token,
            csrf_cookie=result.raw_csrf_token,
            csrf_header="some-other-token",
            audit_context=_audit_context(),
        )


def test_logout_rejects_csrf_token_not_matching_stored_hash():
    service, session_store = _service()
    _seed_user(session_store)
    result = service.login(
        username="officer.somchai",
        password=DUMMY_PASSWORD,
        user_agent=None,
        ip_address=None,
        audit_context=_audit_context(),
    )
    forged_token = "forged-csrf-token-not-issued-by-login"

    with pytest.raises(CsrfValidationError):
        service.logout(
            raw_session_token=result.raw_session_token,
            csrf_cookie=forged_token,
            csrf_header=forged_token,
            audit_context=_audit_context(),
        )


# ---- transaction / persistence failure behavior -----------------------------


def test_unexpected_failure_during_login_rolls_back_and_raises_safely():
    service, session_store = _service()
    _seed_user(session_store)
    session_store.force_error_on_next_flush = OperationalError(
        "INSERT INTO user_session ...", {}, Exception("simulated connection lost")
    )

    with pytest.raises(AuthPersistenceError):
        service.login(
            username="officer.somchai",
            password=DUMMY_PASSWORD,
            user_agent=None,
            ip_address=None,
            audit_context=_audit_context(),
        )

    assert session_store._sessions == {}


def test_persistence_error_never_contains_raw_driver_text():
    service, session_store = _service()
    _seed_user(session_store)
    secret_bearing_message = "mysql://firewatch_app:S3cretPW@127.0.0.1:3306/firewatch_db failed"
    session_store.force_error_on_next_flush = OperationalError(
        "INSERT INTO user_session ...", {}, Exception(secret_bearing_message)
    )

    with pytest.raises(AuthPersistenceError) as excinfo:
        service.login(
            username="officer.somchai",
            password=DUMMY_PASSWORD,
            user_agent=None,
            ip_address=None,
            audit_context=_audit_context(),
        )

    assert "S3cretPW" not in str(excinfo.value)
    assert "mysql://" not in str(excinfo.value)
    assert excinfo.value.__cause__ is not None


def test_unrelated_integrity_error_during_login_is_wrapped_safely():
    service, session_store = _service()
    _seed_user(session_store)
    session_store.force_error_on_next_flush = IntegrityError(
        "INSERT INTO user_session ...", {}, Exception("some constraint violated")
    )

    with pytest.raises(AuthPersistenceError):
        service.login(
            username="officer.somchai",
            password=DUMMY_PASSWORD,
            user_agent=None,
            ip_address=None,
            audit_context=_audit_context(),
        )


# ---- audit logging (Phase 2.4c) ---------------------------------------------


def test_successful_login_creates_exactly_one_success_audit_row():
    service, session_store = _service()
    user = _seed_user(session_store)

    service.login(
        username="officer.somchai",
        password=DUMMY_PASSWORD,
        user_agent=None,
        ip_address=None,
        audit_context=_audit_context(),
    )

    assert len(session_store._audit_logs) == 1
    (audit_log,) = session_store._audit_logs.values()
    assert audit_log.action == AUDIT_ACTION_LOGIN_SUCCESS
    assert audit_log.result == AUDIT_RESULT_SUCCESS
    assert audit_log.resource_type == RESOURCE_TYPE_APP_USER
    assert audit_log.resource_id == str(user.user_id)
    assert audit_log.actor_user_id == user.user_id


def test_unknown_username_creates_exactly_one_failure_audit_with_null_actor():
    service, session_store = _service()

    with pytest.raises(AuthenticationError):
        service.login(
            username="nobody",
            password=DUMMY_PASSWORD,
            user_agent=None,
            ip_address=None,
            audit_context=_audit_context(),
        )

    assert len(session_store._audit_logs) == 1
    (audit_log,) = session_store._audit_logs.values()
    assert audit_log.action == AUDIT_ACTION_LOGIN_FAILURE
    assert audit_log.result == AUDIT_RESULT_FAILURE
    assert audit_log.actor_user_id is None


def test_wrong_password_creates_one_failure_audit_for_the_known_user():
    service, session_store = _service()
    user = _seed_user(session_store)

    with pytest.raises(AuthenticationError):
        service.login(
            username="officer.somchai",
            password="wrong-password",
            user_agent=None,
            ip_address=None,
            audit_context=_audit_context(),
        )

    assert len(session_store._audit_logs) == 1
    (audit_log,) = session_store._audit_logs.values()
    assert audit_log.action == AUDIT_ACTION_LOGIN_FAILURE
    assert audit_log.actor_user_id == user.user_id


def test_inactive_account_login_creates_a_failure_audit_row():
    service, session_store = _service()
    user = _seed_user(session_store, is_active=False)

    with pytest.raises(AuthenticationError):
        service.login(
            username="officer.somchai",
            password=DUMMY_PASSWORD,
            user_agent=None,
            ip_address=None,
            audit_context=_audit_context(),
        )

    assert len(session_store._audit_logs) == 1
    (audit_log,) = session_store._audit_logs.values()
    assert audit_log.action == AUDIT_ACTION_LOGIN_FAILURE
    assert audit_log.actor_user_id == user.user_id
    # Established account behavior (Phase 2.4a/2.4b) is unchanged by
    # adding audit logging.
    assert user.failed_login_count == 0


def test_locked_account_login_creates_a_failure_audit_row():
    service, session_store = _service()
    locked_until = now_naive_utc() + timedelta(minutes=15)
    user = _seed_user(session_store, locked_until=locked_until)

    with pytest.raises(AuthenticationError):
        service.login(
            username="officer.somchai",
            password=DUMMY_PASSWORD,
            user_agent=None,
            ip_address=None,
            audit_context=_audit_context(),
        )

    assert len(session_store._audit_logs) == 1
    (audit_log,) = session_store._audit_logs.values()
    assert audit_log.action == AUDIT_ACTION_LOGIN_FAILURE
    assert audit_log.actor_user_id == user.user_id
    # Lock is neither extended nor cleared by adding audit logging.
    assert user.locked_until == locked_until


def test_login_failure_audit_metadata_never_contains_password_or_username():
    service, session_store = _service()
    _seed_user(session_store)

    with pytest.raises(AuthenticationError):
        service.login(
            username="officer.somchai",
            password="wrong-password",
            user_agent=None,
            ip_address=None,
            audit_context=_audit_context(),
        )

    (audit_log,) = session_store._audit_logs.values()
    assert audit_log.metadata_json is None
    for field in (
        audit_log.action,
        audit_log.resource_type,
        str(audit_log.resource_id),
        audit_log.route,
    ):
        assert "wrong-password" not in field
        assert "officer.somchai" not in field


def test_login_success_audit_never_contains_session_or_csrf_token():
    service, session_store = _service()
    _seed_user(session_store)

    result = service.login(
        username="officer.somchai",
        password=DUMMY_PASSWORD,
        user_agent=None,
        ip_address=None,
        audit_context=_audit_context(),
    )

    (audit_log,) = session_store._audit_logs.values()
    assert audit_log.metadata_json is None
    assert result.raw_session_token not in (audit_log.route, audit_log.action, str(audit_log.resource_id))
    assert result.raw_csrf_token not in (audit_log.route, audit_log.action, str(audit_log.resource_id))


def test_login_transaction_failure_rolls_back_session_counter_and_audit_together():
    service, session_store = _service()
    _seed_user(session_store)
    session_store.force_error_on_next_flush = OperationalError(
        "INSERT INTO user_session ...", {}, Exception("simulated connection lost")
    )

    with pytest.raises(AuthPersistenceError):
        service.login(
            username="officer.somchai",
            password=DUMMY_PASSWORD,
            user_agent=None,
            ip_address=None,
            audit_context=_audit_context(),
        )

    assert session_store._sessions == {}
    assert session_store._audit_logs == {}


def test_logout_creates_exactly_one_success_audit_row():
    service, session_store = _service()
    _seed_user(session_store)
    result = service.login(
        username="officer.somchai",
        password=DUMMY_PASSWORD,
        user_agent=None,
        ip_address=None,
        audit_context=_audit_context(),
    )
    audit_count_after_login = len(session_store._audit_logs)

    service.logout(
        raw_session_token=result.raw_session_token,
        csrf_cookie=result.raw_csrf_token,
        csrf_header=result.raw_csrf_token,
        audit_context=_audit_context(),
    )

    assert len(session_store._audit_logs) == audit_count_after_login + 1
    logout_audit = next(
        log for log in session_store._audit_logs.values() if log.action == AUDIT_ACTION_LOGOUT_SUCCESS
    )
    assert logout_audit.result == AUDIT_RESULT_SUCCESS
    assert logout_audit.resource_type == RESOURCE_TYPE_USER_SESSION
    assert logout_audit.metadata_json is None
    assert result.raw_session_token not in (logout_audit.route, str(logout_audit.resource_id))
    assert result.raw_csrf_token not in (logout_audit.route, str(logout_audit.resource_id))


def test_logout_session_revocation_and_audit_commit_together():
    service, session_store = _service()
    _seed_user(session_store)
    result = service.login(
        username="officer.somchai",
        password=DUMMY_PASSWORD,
        user_agent=None,
        ip_address=None,
        audit_context=_audit_context(),
    )
    commit_count_after_login = session_store.commit_count

    service.logout(
        raw_session_token=result.raw_session_token,
        csrf_cookie=result.raw_csrf_token,
        csrf_header=result.raw_csrf_token,
        audit_context=_audit_context(),
    )

    (stored_session,) = session_store._sessions.values()
    assert stored_session.revoked_at is not None
    # Exactly one additional commit for the whole revoke+audit operation.
    assert session_store.commit_count == commit_count_after_login + 1


def test_logout_transaction_failure_rolls_back_revocation_and_audit_together():
    # revoke() mutates the already-tracked UserSession object in place
    # (not a new row insert), so FakeSession's shallow dict-snapshot
    # rollback() cannot re-assert "revoked_at reverted to None" the way a
    # real SQLAlchemy Session's rollback would (via object expiry) --
    # what this fake *can* faithfully verify is that no new audit row
    # was durably committed and that rollback (not commit) is what ran.
    service, session_store = _service()
    _seed_user(session_store)
    result = service.login(
        username="officer.somchai",
        password=DUMMY_PASSWORD,
        user_agent=None,
        ip_address=None,
        audit_context=_audit_context(),
    )
    audit_count_after_login = len(session_store._audit_logs)
    commit_count_after_login = session_store.commit_count
    session_store.force_error_on_next_flush = OperationalError(
        "UPDATE user_session ...", {}, Exception("simulated connection lost")
    )

    with pytest.raises(AuthPersistenceError):
        service.logout(
            raw_session_token=result.raw_session_token,
            csrf_cookie=result.raw_csrf_token,
            csrf_header=result.raw_csrf_token,
            audit_context=_audit_context(),
        )

    assert len(session_store._audit_logs) == audit_count_after_login
    assert session_store.commit_count == commit_count_after_login
    assert session_store.rollback_count >= 1
