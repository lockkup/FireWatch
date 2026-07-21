from datetime import datetime

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models.user import AppUser


class UserRepository:
    """Persistence-only access to app_user.

    Deliberately contains no business logic: username normalization,
    password verification, lockout-threshold decisions, and transaction
    orchestration (commit/rollback) all belong to AuthService, not here --
    this class only ever flushes, never commits or rolls back the outer
    transaction.
    """

    def __init__(self, db: Session) -> None:
        self._db = db

    def find_by_username(self, normalized_username: str) -> AppUser | None:
        """Callers must pass an already-normalized username (see
        app.core.security.normalize_username) -- this repository does not
        normalize on the caller's behalf."""
        return self._db.scalar(select(AppUser).where(AppUser.username == normalized_username))

    def find_by_id(self, user_id: int) -> AppUser | None:
        return self._db.scalar(select(AppUser).where(AppUser.user_id == user_id))

    def add_user(self, user: AppUser) -> AppUser:
        """For controlled bootstrap use only (scripts/create_admin.py) in
        Phase 2.4a -- no user-management API endpoint exists yet."""
        self._db.add(user)
        self._db.flush()
        return user

    def record_failed_login_attempt(
        self, user: AppUser, *, failed_login_count: int, locked_until: datetime | None
    ) -> None:
        user.failed_login_count = failed_login_count
        user.locked_until = locked_until
        self._db.flush()

    def reset_failed_login_state(self, user: AppUser) -> None:
        user.failed_login_count = 0
        user.locked_until = None
        self._db.flush()
