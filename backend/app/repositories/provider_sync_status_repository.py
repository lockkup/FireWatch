from datetime import datetime

from sqlalchemy import select, update
from sqlalchemy.orm import Session

from app.models.provider_sync_status import ProviderSyncStatus


class ProviderSyncStatusRepository:
    """Persistence-only access to provider_sync_status (Phase 2.8A).

    Deliberately contains no scheduling policy beyond the atomic claim
    itself: try_claim() issues one guarded SQL UPDATE with its
    idle-or-stale condition baked into the WHERE clause -- never a
    separate SELECT-then-UPDATE, which would be a classic
    check-then-act race between two worker processes. This class only
    ever flushes, never commits or rolls back the outer transaction;
    HotspotIngestionOrchestrator owns every commit.
    """

    def __init__(self, db: Session) -> None:
        self._db = db

    def get_by_provider(self, provider: str) -> ProviderSyncStatus | None:
        return self._db.scalar(
            select(ProviderSyncStatus).where(ProviderSyncStatus.provider == provider)
        )

    def initialize_if_absent(self, provider: str) -> ProviderSyncStatus:
        """Creates a fresh, never_run row for `provider` if one doesn't
        already exist -- idempotent, safe to call at the start of every
        cycle. Never overwrites an existing row's state."""
        existing = self.get_by_provider(provider)
        if existing is not None:
            return existing
        row = ProviderSyncStatus(provider=provider)
        self._db.add(row)
        self._db.flush()
        return row

    def try_claim(self, provider: str, *, now: datetime, stale_before: datetime) -> bool:
        """Atomically claims `provider` for one cycle in a single guarded
        UPDATE. Succeeds (returns True) only if the row is currently
        idle (is_running=False) or its heartbeat (updated_at) is older
        than `stale_before` -- an abandoned claim left behind by a
        crashed process. Only safe for a single MySQL instance: this
        relies on ordinary row-level locking during one UPDATE
        statement, not a distributed lock, and never claims otherwise.
        """
        result = self._db.execute(
            update(ProviderSyncStatus)
            .where(ProviderSyncStatus.provider == provider)
            .where(
                (ProviderSyncStatus.is_running.is_(False))
                | (ProviderSyncStatus.updated_at < stale_before)
            )
            .values(is_running=True, last_attempt_at=now, updated_at=now)
        )
        self._db.flush()
        return result.rowcount == 1

    def heartbeat(self, provider: str, *, now: datetime) -> None:
        """Updates only the heartbeat timestamp -- called after every
        completed monitoring-area/source unit so a crashed process's
        claim can later be recognized as stale using the same column."""
        self._db.execute(
            update(ProviderSyncStatus)
            .where(ProviderSyncStatus.provider == provider)
            .values(updated_at=now)
        )
        self._db.flush()

    def finalize(
        self,
        provider: str,
        *,
        last_status: str,
        now: datetime,
        last_success_at: datetime | None,
        consecutive_failures: int,
        next_scheduled_at: datetime,
    ) -> None:
        """Releases the claim (is_running=False) and records the cycle's
        outcome -- used for every terminal path (success, partial
        failure, total failure, no-op, and the exceptional/shutdown
        path), never leaving is_running=True."""
        self._db.execute(
            update(ProviderSyncStatus)
            .where(ProviderSyncStatus.provider == provider)
            .values(
                is_running=False,
                last_status=last_status,
                last_success_at=last_success_at,
                consecutive_failures=consecutive_failures,
                next_scheduled_at=next_scheduled_at,
                updated_at=now,
            )
        )
        self._db.flush()
