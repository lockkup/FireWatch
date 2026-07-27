from datetime import datetime

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.models.fire_alert_user_state import FireAlertUserState


class FireAlertUserStateRepository:
    """Persistence-only access to fire_alert_user_state (Phase 4B -- Web
    Alert Polling and Notification Center).

    Deliberately contains no business logic: transition/validation
    decisions belong to FireAlertNotificationService, not here -- this
    class only ever adds/flushes/reads, never commits or rolls back the
    outer transaction. There is no delete, decrement, or reset method of
    any kind -- advance_last_seen_through() below is the only mutation,
    and it is a strictly-forward, no-op-if-not-forward operation.
    """

    def __init__(self, db: Session) -> None:
        self._db = db

    def get_by_user_id(self, user_id: int) -> FireAlertUserState | None:
        """Plain, unlocked read for GET /fire-alerts/summary -- never
        used ahead of a mark-seen mutation (see
        get_by_user_id_for_update() below)."""
        return self._db.scalar(
            select(FireAlertUserState).where(FireAlertUserState.user_id == user_id)
        )

    def get_by_user_id_for_update(self, user_id: int) -> FireAlertUserState | None:
        """Row-locked read (SELECT ... FOR UPDATE) for
        FireAlertNotificationService.mark_seen_through() -- a concurrent
        transaction attempting this same locked read blocks until this
        transaction commits or rolls back, then observes the
        now-committed cursor, instead of two concurrent mark-seen calls
        both reading a stale cursor and one clobbering the other's
        higher value (a lost update). Never commits or rolls back --
        lock release is entirely the caller's normal commit()/rollback()."""
        return self._db.scalar(
            select(FireAlertUserState).where(FireAlertUserState.user_id == user_id).with_for_update()
        )

    def create_initial(self, user_id: int) -> FireAlertUserState:
        """Inserts a fresh, empty (last_seen_alert_id=NULL) state row for
        a user who has never had one.

        Wrapped in a nested transaction (SAVEPOINT) so a concurrent
        first-creation race -- two requests both finding no existing row
        and both trying to insert one -- only rolls back this one row,
        not the caller's whole transaction. fire_alert_user_state.user_id
        is the primary key, so re-selecting by that identity after an
        IntegrityError reliably identifies the race and returns the
        winner's already-committed row, mirroring
        FireAlertRepository.add()'s identical dedup-race pattern."""
        state = FireAlertUserState(user_id=user_id, last_seen_alert_id=None, last_seen_at=None)
        try:
            with self._db.begin_nested():
                self._db.add(state)
                self._db.flush()
        except IntegrityError:
            existing = self.get_by_user_id(user_id)
            if existing is not None:
                return existing
            raise
        return state

    def advance_last_seen_through(
        self, state: FireAlertUserState, *, through_alert_id: int, seen_at: datetime
    ) -> None:
        """Moves the cursor forward to through_alert_id -- a strict
        no-op (state left completely unchanged) if through_alert_id is
        not greater than the current cursor, so a lower or equal
        mark-seen request can never overwrite a higher one already
        stored. The caller must already hold this row's lock (via
        get_by_user_id_for_update()) before calling this method."""
        if state.last_seen_alert_id is None or through_alert_id > state.last_seen_alert_id:
            state.last_seen_alert_id = through_alert_id
            state.last_seen_at = seen_at
        self._db.flush()
