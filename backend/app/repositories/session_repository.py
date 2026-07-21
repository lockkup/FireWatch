from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.security import now_naive_utc
from app.models.user_session import UserSession


class SessionRepository:
    """Persistence-only access to user_session.

    Deliberately contains no business logic: token generation/hashing,
    CSRF validation, and transaction orchestration (commit/rollback) all
    belong to AuthService, not here -- this class only ever flushes, never
    commits or rolls back the outer transaction.
    """

    def __init__(self, db: Session) -> None:
        self._db = db

    def add_session(self, session: UserSession) -> UserSession:
        self._db.add(session)
        self._db.flush()
        return session

    def find_valid_session_by_token_hash(self, session_token_hash: str) -> UserSession | None:
        """Returns the session only if it exists, is not revoked, and has
        not passed its absolute expiration -- a missing, unknown, revoked,
        or expired token all resolve to the same None result, so callers
        get one uniform "not authenticated" signal regardless of which
        condition applies (see AuthService, which must respond identically
        to all of them)."""
        now = now_naive_utc()
        return self._db.scalar(
            select(UserSession).where(
                UserSession.session_token_hash == session_token_hash,
                UserSession.revoked_at.is_(None),
                UserSession.expires_at > now,
            )
        )

    def revoke(self, session: UserSession) -> None:
        session.revoked_at = now_naive_utc()
        self._db.flush()

    def touch_last_seen(self, session: UserSession) -> None:
        """Updates last_seen_at only -- never touches expires_at. Session
        expiration is absolute, not sliding."""
        session.last_seen_at = now_naive_utc()
        self._db.flush()
