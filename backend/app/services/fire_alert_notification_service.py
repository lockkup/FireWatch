from contextlib import contextmanager
from dataclasses import dataclass
from datetime import datetime
from typing import Callable, Iterator

from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from app.core.security import now_naive_utc
from app.models.fire_alert import FireAlert
from app.repositories.fire_alert_repository import FireAlertRepository
from app.repositories.fire_alert_user_state_repository import FireAlertUserStateRepository
from app.services.fire_alert_management_service import FireAlertNotFoundError

# ---- Phase 4B: Web Alert Polling and Notification Center -------------------
#
# Narrowly scoped: this service only ever reads fire_alert aggregate
# counts/keyset pages and reads/advances one user's notification "seen"
# cursor. It never creates, edits, deletes, or changes the lifecycle of
# a fire_alert row -- FireAlertManagementService (Phase 3D) remains the
# only code path that ever calls acknowledge()/resolve(). No audit row
# is written for mark_seen_through() -- this is internal per-user UI
# state, not a business action, and Phase 4B's approved scope does not
# include auditing it.


@dataclass(frozen=True)
class FireAlertSummary:
    unseen_count: int
    active_count: int
    open_count: int
    critical_open_count: int
    latest_alert_id: int | None
    last_changed_at: datetime | None
    last_seen_alert_id: int | None


@dataclass(frozen=True)
class FireAlertUpdatesPage:
    items: list[FireAlert]
    next_after_alert_id: int
    has_more: bool


class FireAlertNotificationPersistenceError(Exception):
    """Raised for an unexpected database failure. Never carries the
    original driver exception's raw text -- only a generic, safe
    description. The original exception remains available via __cause__
    for internal diagnostics only, never for display to a caller."""


class FireAlertNotificationService:
    def __init__(
        self,
        db: Session,
        *,
        fire_alert_repository: FireAlertRepository | None = None,
        user_state_repository: FireAlertUserStateRepository | None = None,
        now_fn: Callable[[], datetime] = now_naive_utc,
    ) -> None:
        self._db = db
        self._alerts = fire_alert_repository or FireAlertRepository(db)
        self._user_states = user_state_repository or FireAlertUserStateRepository(db)
        self._now_fn = now_fn

    # ---- reads --------------------------------------------------------

    def get_summary(self, user_id: int) -> FireAlertSummary:
        state = self._user_states.get_by_user_id(user_id)
        last_seen_alert_id = state.last_seen_alert_id if state is not None else None

        return FireAlertSummary(
            unseen_count=self._alerts.count_unseen(last_seen_alert_id),
            active_count=self._alerts.count_active(),
            open_count=self._alerts.count_open(),
            critical_open_count=self._alerts.count_critical_open(),
            latest_alert_id=self._alerts.get_latest_alert_id(),
            last_changed_at=self._alerts.get_last_changed_at(),
            last_seen_alert_id=last_seen_alert_id,
        )

    def list_updates(self, user_id: int, *, after_alert_id: int, limit: int) -> FireAlertUpdatesPage:
        """Keyset-paginated, strictly-ascending page of every fire_alert
        created after after_alert_id -- identical for every user (a
        fire_alert is org-wide monitoring data, not per-user owned data;
        `user_id` is accepted for interface symmetry with the other two
        operations and left available for a future per-user filter, but
        is not used to restrict this query today). Over-fetches by one
        row to determine has_more without a separate COUNT query."""
        del user_id  # not used to filter -- see docstring
        rows = self._alerts.list_after(after_alert_id, limit=limit + 1)
        has_more = len(rows) > limit
        items = rows[:limit]
        next_after_alert_id = items[-1].alert_id if items else after_alert_id
        return FireAlertUpdatesPage(items=items, next_after_alert_id=next_after_alert_id, has_more=has_more)

    # ---- mutation -------------------------------------------------------

    @contextmanager
    def _locked_transaction(self) -> Iterator[None]:
        """Ensures the row lock get_by_user_id_for_update() acquires
        always ends in exactly one commit or rollback. Mirrors
        FireAlertManagementService._locked_transaction()'s SQLAlchemyError
        policy: rolled back and re-raised as the sanitized
        FireAlertNotificationPersistenceError. (FireAlertNotFoundError is
        validated by mark_seen_through() before this context manager is
        ever entered -- no lock is acquired and there is nothing to roll
        back for that case.)"""
        try:
            yield
        except SQLAlchemyError as exc:
            self._db.rollback()
            raise FireAlertNotificationPersistenceError(
                "fire alert notification state update failed unexpectedly during persistence"
            ) from exc

    def mark_seen_through(self, user_id: int, *, through_alert_id: int) -> FireAlertSummary:
        # Validated before any lock/transaction begins -- a not-found
        # alert never acquires a row lock or opens a mutation.
        if self._alerts.get_by_id(through_alert_id) is None:
            raise FireAlertNotFoundError(through_alert_id)

        with self._locked_transaction():
            state = self._user_states.get_by_user_id_for_update(user_id)
            if state is None:
                # create_initial() is itself race-safe (PK-violation
                # recovery against a concurrent first-creation), but the
                # row it returns is not yet locked in *this*
                # transaction -- re-acquire the lock so the advance
                # below is race-safe against a second concurrent
                # mark-seen call for the same user.
                self._user_states.create_initial(user_id)
                state = self._user_states.get_by_user_id_for_update(user_id)

            self._user_states.advance_last_seen_through(
                state, through_alert_id=through_alert_id, seen_at=self._now_fn()
            )
            self._db.commit()

        return self.get_summary(user_id)
