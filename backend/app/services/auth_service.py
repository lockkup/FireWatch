from dataclasses import dataclass
from datetime import datetime, timedelta

from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from app.core.config import Settings, get_settings
from app.core.constants import USER_SESSION_USER_AGENT_MAX_LENGTH
from app.core.security import (
    GENERIC_AUTH_FAILURE_MESSAGE,
    AuthenticationError,
    AuthPersistenceError,
    generate_opaque_token,
    hash_token,
    normalize_username,
    now_naive_utc,
    perform_dummy_password_verification,
    truncate_safely,
    validate_csrf,
    verify_password,
)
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
    AuditContext,
    AuditService,
)


@dataclass(frozen=True)
class LoginResult:
    """Everything the API layer needs to set cookies and build a safe
    response -- never includes password_hash, and the two raw token
    values exist only transiently here, never persisted or logged."""

    user: AppUser
    raw_session_token: str
    raw_csrf_token: str
    expires_at: datetime


class AuthService:
    """Login, session validation, and logout for Phase 2.4a, plus the
    Phase 2.4c audit rows that accompany login/logout.

    Owns every transaction boundary: repositories here (including
    AuditLogRepository, via AuditService) only ever flush, never commit
    or roll back. Every audit row this service writes is added to the
    same transaction as the business mutation it accompanies -- a single
    self._db.commit() persists both together, and a single rollback on
    failure discards both. Does not implement general role-based
    authorization (Phase 2.4b's require_role() covers that separately).
    """

    def __init__(
        self,
        db: Session,
        *,
        settings: Settings | None = None,
        user_repository: UserRepository | None = None,
        session_repository: SessionRepository | None = None,
        audit_service: AuditService | None = None,
    ) -> None:
        self._db = db
        self._settings = settings or get_settings()
        self._users = user_repository or UserRepository(db)
        self._sessions = session_repository or SessionRepository(db)
        self._audit = audit_service or AuditService(db)

    # ---- login ----------------------------------------------------------

    def login(
        self,
        *,
        username: str,
        password: str,
        user_agent: str | None,
        ip_address: str | None,
        audit_context: AuditContext,
    ) -> LoginResult:
        normalized_username = normalize_username(username)

        try:
            user = self._users.find_by_username(normalized_username)
            if user is None:
                # Still perform a real Argon2 verification against a fixed
                # dummy hash, so a nonexistent-username attempt takes
                # approximately the same time as a real-username-wrong-
                # password attempt -- reduces (does not eliminate)
                # username enumeration via response timing.
                perform_dummy_password_verification()
                self._audit.record(
                    action=AUDIT_ACTION_LOGIN_FAILURE,
                    resource_type=RESOURCE_TYPE_APP_USER,
                    result=AUDIT_RESULT_FAILURE,
                    context=audit_context,
                    actor_user_id=None,
                )
                self._db.commit()
                raise AuthenticationError(GENERIC_AUTH_FAILURE_MESSAGE)

            # Exactly one Argon2 verification happens on every path that
            # reaches this point (nonexistent username above uses the
            # dummy hash instead) -- including inactive and locked
            # accounts. Checking is_active/locked_until only *after*
            # verification, rather than before it, means every existing
            # username takes the same Argon2-bound time regardless of
            # account state, closing the timing side channel that would
            # otherwise let account state be inferred from response time.
            # Every failure branch below now performs exactly one audit
            # write + commit, uniformly -- this doesn't reintroduce a
            # timing signal, since all four rejection paths (nonexistent
            # username, wrong password, inactive, locked) pay the same
            # one-Argon2-op-plus-one-commit cost.
            is_valid, rehashed_password = verify_password(password, user.password_hash)

            if self._is_locked_or_inactive(user):
                self._audit.record(
                    action=AUDIT_ACTION_LOGIN_FAILURE,
                    resource_type=RESOURCE_TYPE_APP_USER,
                    resource_id=str(user.user_id),
                    result=AUDIT_RESULT_FAILURE,
                    context=audit_context,
                    actor_user_id=user.user_id,
                )
                self._db.commit()
                raise AuthenticationError(GENERIC_AUTH_FAILURE_MESSAGE)

            if not is_valid:
                self._record_failed_attempt(user)
                self._audit.record(
                    action=AUDIT_ACTION_LOGIN_FAILURE,
                    resource_type=RESOURCE_TYPE_APP_USER,
                    resource_id=str(user.user_id),
                    result=AUDIT_RESULT_FAILURE,
                    context=audit_context,
                    actor_user_id=user.user_id,
                )
                self._db.commit()
                raise AuthenticationError(GENERIC_AUTH_FAILURE_MESSAGE)

            if rehashed_password is not None:
                user.password_hash = rehashed_password
            self._users.reset_failed_login_state(user)

            raw_session_token = generate_opaque_token()
            raw_csrf_token = generate_opaque_token()
            expires_at = now_naive_utc() + timedelta(hours=self._settings.AUTH_SESSION_HOURS)

            session = UserSession(
                user_id=user.user_id,
                session_token_hash=hash_token(raw_session_token),
                csrf_token_hash=hash_token(raw_csrf_token),
                expires_at=expires_at,
                user_agent=truncate_safely(user_agent, USER_SESSION_USER_AGENT_MAX_LENGTH),
                ip_address=ip_address,
            )
            self._sessions.add_session(session)
            self._audit.record(
                action=AUDIT_ACTION_LOGIN_SUCCESS,
                resource_type=RESOURCE_TYPE_APP_USER,
                resource_id=str(user.user_id),
                result=AUDIT_RESULT_SUCCESS,
                context=audit_context,
                actor_user_id=user.user_id,
            )
            self._db.commit()
        except AuthenticationError:
            raise
        except SQLAlchemyError as exc:
            self._db.rollback()
            raise AuthPersistenceError(
                "authentication failed unexpectedly during persistence"
            ) from exc

        return LoginResult(
            user=user,
            raw_session_token=raw_session_token,
            raw_csrf_token=raw_csrf_token,
            expires_at=expires_at,
        )

    def _is_locked_or_inactive(self, user: AppUser) -> bool:
        if not user.is_active:
            return True
        if user.locked_until is not None and user.locked_until > now_naive_utc():
            return True
        return False

    def _record_failed_attempt(self, user: AppUser) -> None:
        new_count = user.failed_login_count + 1
        locked_until = user.locked_until
        if new_count >= self._settings.AUTH_MAX_FAILED_ATTEMPTS:
            # Locking here means a subsequent attempt is rejected by the
            # _is_locked_or_inactive() check in login() before ever
            # reaching this method again -- lockout is never repeatedly
            # re-extended by attempts made while already locked, only by
            # a fresh failure after the previous lock has expired.
            locked_until = now_naive_utc() + timedelta(minutes=self._settings.AUTH_LOCKOUT_MINUTES)
        self._users.record_failed_login_attempt(
            user, failed_login_count=new_count, locked_until=locked_until
        )

    # ---- session validation ----------------------------------------------

    def get_current_user(self, *, raw_session_token: str | None) -> AppUser:
        try:
            session, user = self._load_valid_session_and_active_user(raw_session_token)
            self._sessions.touch_last_seen(session)
            self._db.commit()
        except AuthenticationError:
            raise
        except SQLAlchemyError as exc:
            self._db.rollback()
            raise AuthPersistenceError(
                "session validation failed unexpectedly during persistence"
            ) from exc

        return user

    def _load_valid_session_and_active_user(
        self, raw_session_token: str | None
    ) -> tuple[UserSession, AppUser]:
        if not raw_session_token:
            raise AuthenticationError(GENERIC_AUTH_FAILURE_MESSAGE)

        session = self._sessions.find_valid_session_by_token_hash(hash_token(raw_session_token))
        if session is None:
            raise AuthenticationError(GENERIC_AUTH_FAILURE_MESSAGE)

        user = self._users.find_by_id(session.user_id)
        if user is None or not user.is_active:
            raise AuthenticationError(GENERIC_AUTH_FAILURE_MESSAGE)

        return session, user

    # ---- logout -----------------------------------------------------------

    def logout(
        self,
        *,
        raw_session_token: str | None,
        csrf_cookie: str | None,
        csrf_header: str | None,
        audit_context: AuditContext,
    ) -> None:
        try:
            session, user = self._load_valid_session_and_active_user(raw_session_token)
        except SQLAlchemyError as exc:
            self._db.rollback()
            raise AuthPersistenceError(
                "session lookup failed unexpectedly during persistence"
            ) from exc
        # AuthenticationError from the lookup above propagates directly --
        # no database write has happened yet, so there is nothing to roll
        # back.

        # Raises CsrfValidationError directly on any mismatch; also a pure
        # in-memory check, nothing to roll back.
        validate_csrf(
            cookie_value=csrf_cookie,
            header_value=csrf_header,
            expected_hash=session.csrf_token_hash,
        )

        try:
            self._sessions.revoke(session)
            self._audit.record(
                action=AUDIT_ACTION_LOGOUT_SUCCESS,
                resource_type=RESOURCE_TYPE_USER_SESSION,
                resource_id=str(session.session_id),
                result=AUDIT_RESULT_SUCCESS,
                context=audit_context,
                actor_user_id=user.user_id,
            )
            self._db.commit()
        except SQLAlchemyError as exc:
            self._db.rollback()
            raise AuthPersistenceError(
                "logout failed unexpectedly during persistence"
            ) from exc
