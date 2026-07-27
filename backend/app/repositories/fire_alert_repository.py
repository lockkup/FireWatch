from datetime import datetime

from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.constants import (
    FIRE_ALERT_SEVERITY_CRITICAL,
    FIRE_ALERT_STATUS_ACKNOWLEDGED,
    FIRE_ALERT_STATUS_OPEN,
    FIRE_ALERT_STATUS_RESOLVED,
)
from app.models.fire_alert import FireAlert

_ACTIVE_STATUSES = (FIRE_ALERT_STATUS_OPEN, FIRE_ALERT_STATUS_ACKNOWLEDGED)


class FireAlertDuplicateError(Exception):
    """Internal signal raised by FireAlertRepository.add() when a
    concurrent transaction won the race on risk_evaluation_id between
    this transaction's own idempotency check and its insert. Caught and
    handled by FireAlertGenerationService -- never expected to propagate
    out of this package, mirroring
    HotspotRiskEvaluationDuplicateError's identical role."""

    def __init__(self, risk_evaluation_id: int) -> None:
        super().__init__("fire_alert identity conflict detected during insert")
        self.risk_evaluation_id = risk_evaluation_id


class FireAlertRepository:
    """Persistence-only access to fire_alert (Phase 3C generation;
    Phase 3D query/lifecycle reads and mutations).

    Deliberately contains no business logic: eligibility evaluation
    (Phase 3C) and lifecycle-transition validation (Phase 3D) belong to
    FireAlertGenerationService/FireAlertManagementService, not here --
    this class only ever adds/flushes/reads, never commits or rolls back
    the outer transaction. There is no delete, hard_delete, or generic
    update/status-setter method of any kind -- mark_acknowledged() and
    mark_resolved() below are the only two lifecycle-mutating methods,
    each applying exactly the fields its own name implies, never an
    arbitrary caller-supplied field set.
    """

    def __init__(self, db: Session) -> None:
        self._db = db

    def get_by_risk_evaluation_id(self, risk_evaluation_id: int) -> FireAlert | None:
        """The exact risk_evaluation_id lookup backing both idempotent
        re-generation (an alert already exists -- return it, never
        insert a duplicate) and concurrent unique-race recovery (add()
        below re-selects by this same identity after losing a race)."""
        return self._db.scalar(
            select(FireAlert).where(FireAlert.risk_evaluation_id == risk_evaluation_id)
        )

    def add(self, alert: FireAlert) -> FireAlert:
        """Insert a new alert row.

        Wrapped in a nested transaction (SAVEPOINT) so a concurrent
        insert of the same risk_evaluation_id -- a race between this
        transaction's earlier get_by_risk_evaluation_id() check and this
        insert -- only rolls back this one row, not the caller's whole
        batch. Mirrors HotspotRiskEvaluationRepository.add()'s identical
        dedup-race pattern exactly: fire_alert has exactly one UNIQUE
        constraint (uq_fire_alert_risk_evaluation_id), so re-selecting by
        that identity after an IntegrityError reliably identifies the
        race without parsing driver-specific constraint-name text out of
        the raw exception."""
        try:
            with self._db.begin_nested():
                self._db.add(alert)
                self._db.flush()
        except IntegrityError as exc:
            existing = self.get_by_risk_evaluation_id(alert.risk_evaluation_id)
            if existing is not None:
                raise FireAlertDuplicateError(alert.risk_evaluation_id) from exc
            # Not the identity race -- some other, unrelated integrity
            # failure. Let it propagate so the caller's transaction
            # policy handles it.
            raise
        return alert

    # ---- Phase 3D: read access for the query/lifecycle-management API ----

    def get_by_id(self, alert_id: int) -> FireAlert | None:
        """Plain, unlocked read for GET /fire-alerts/{alert_id} -- never
        used ahead of a lifecycle mutation (see get_by_id_for_update()
        below)."""
        return self._db.scalar(select(FireAlert).where(FireAlert.alert_id == alert_id))

    def get_by_id_for_update(self, alert_id: int) -> FireAlert | None:
        """Row-locked read (SELECT ... FOR UPDATE) for every lifecycle
        mutation (FireAlertManagementService.acknowledge()/resolve()) --
        a concurrent transaction attempting this same locked read blocks
        until this transaction commits or rolls back, then observes the
        now-committed alert_status, instead of two concurrent
        transactions both reading a stale status and both successfully
        overwriting each other (a lost update, with two contradictory
        audit rows). Exact same PK predicate as get_by_id() above, which
        remains unlocked and is still used for every read-only GET.
        Never commits or rolls back -- lock release is entirely the
        caller's normal commit()/rollback()."""
        return self._db.scalar(
            select(FireAlert).where(FireAlert.alert_id == alert_id).with_for_update()
        )

    # NOTE: list_after() is deliberately defined before list() below -- a
    # `-> list[FireAlert]` return annotation written *after* a method
    # named `list` is defined would resolve `list` against this class's
    # own `list` method (shadowed in the class body's namespace at
    # definition time), not the builtin, raising `TypeError: 'function'
    # object is not subscriptable` (see the identical correction in
    # monitoring_area_repository.py/monitoring_zone_repository.py).
    def list_after(self, after_alert_id: int, *, limit: int) -> list[FireAlert]:
        """Keyset-paginated read for GET /fire-alerts/updates -- strictly
        alert_id > after_alert_id, ordered alert_id ASC, never OFFSET
        (which could skip or repeat rows under concurrent inserts).
        `limit` is exactly what the caller wants returned -- the
        service layer (FireAlertNotificationService.list_updates())
        decides whether to over-fetch by one row to detect has_more."""
        return list(
            self._db.scalars(
                select(FireAlert)
                .where(FireAlert.alert_id > after_alert_id)
                .order_by(FireAlert.alert_id.asc())
                .limit(limit)
            )
        )

    def list(
        self,
        *,
        alert_status: str | None = None,
        severity: str | None = None,
        monitoring_area_id: int | None = None,
        zone_id: int | None = None,
        hotspot_id: int | None = None,
        created_from: datetime | None = None,
        created_to: datetime | None = None,
        skip: int = 0,
        limit: int = 100,
    ) -> list[FireAlert]:
        """General-purpose listing for GET /fire-alerts (Phase 3D) --
        every filter is optional and additive; omitting all of them
        returns every alert, newest first. created_from/created_to are
        both INCLUSIVE bounds on created_at. Deterministic ordering:
        created_at DESC, alert_id DESC (a stable tiebreaker for rows
        sharing the same created_at, e.g. two alerts generated in the
        same batch)."""
        stmt = select(FireAlert)
        if alert_status is not None:
            stmt = stmt.where(FireAlert.alert_status == alert_status)
        if severity is not None:
            stmt = stmt.where(FireAlert.severity == severity)
        if monitoring_area_id is not None:
            stmt = stmt.where(FireAlert.monitoring_area_id == monitoring_area_id)
        if zone_id is not None:
            stmt = stmt.where(FireAlert.zone_id == zone_id)
        if hotspot_id is not None:
            stmt = stmt.where(FireAlert.hotspot_id == hotspot_id)
        if created_from is not None:
            stmt = stmt.where(FireAlert.created_at >= created_from)
        if created_to is not None:
            stmt = stmt.where(FireAlert.created_at <= created_to)
        stmt = (
            stmt.order_by(FireAlert.created_at.desc(), FireAlert.alert_id.desc())
            .offset(skip)
            .limit(limit)
        )
        return list(self._db.scalars(stmt))

    def mark_acknowledged(
        self, alert: FireAlert, *, acknowledged_at: datetime, acknowledged_by: int
    ) -> None:
        """Applies exactly the three fields an acknowledge transition
        changes -- alert_status, acknowledged_at, acknowledged_by.
        updated_at advances via the model's own onupdate=func.now()
        convention, never set explicitly here. The caller
        (FireAlertManagementService.acknowledge()) has already validated
        the transition is allowed before calling this method."""
        alert.alert_status = FIRE_ALERT_STATUS_ACKNOWLEDGED
        alert.acknowledged_at = acknowledged_at
        alert.acknowledged_by = acknowledged_by
        self._db.flush()

    def mark_resolved(self, alert: FireAlert, *, resolved_at: datetime, resolved_by: int) -> None:
        """Applies exactly the three fields a resolve transition changes
        -- alert_status, resolved_at, resolved_by. Never touches
        acknowledged_at/acknowledged_by -- a direct open->resolved
        transition leaves both NULL, matching the approved Phase 3D
        lifecycle policy. The caller
        (FireAlertManagementService.resolve()) has already validated the
        transition is allowed before calling this method."""
        alert.alert_status = FIRE_ALERT_STATUS_RESOLVED
        alert.resolved_at = resolved_at
        alert.resolved_by = resolved_by
        self._db.flush()

    # ---- Phase 4B: indexed aggregate reads for the notification summary --
    #
    # Every method below is a single indexed aggregate query (COUNT/MAX)
    # -- never a full table scan into Python. alert_status and alert_id
    # both have a dedicated index (see app/models/fire_alert.py), and
    # created_at/updated_at columns are indexed via
    # ix_fire_alert_created_at_alert_id.

    def count_unseen(self, after_alert_id: int | None) -> int:
        """Every unresolved alert with alert_id > after_alert_id -- or,
        when after_alert_id is None (a user who has never marked
        anything seen), every unresolved alert regardless of id."""
        stmt = select(func.count()).select_from(FireAlert).where(
            FireAlert.alert_status != FIRE_ALERT_STATUS_RESOLVED
        )
        if after_alert_id is not None:
            stmt = stmt.where(FireAlert.alert_id > after_alert_id)
        return self._db.scalar(stmt) or 0

    def count_active(self) -> int:
        return self._db.scalar(
            select(func.count()).select_from(FireAlert).where(FireAlert.alert_status.in_(_ACTIVE_STATUSES))
        ) or 0

    def count_open(self) -> int:
        return self._db.scalar(
            select(func.count()).select_from(FireAlert).where(FireAlert.alert_status == FIRE_ALERT_STATUS_OPEN)
        ) or 0

    def count_critical_open(self) -> int:
        return self._db.scalar(
            select(func.count())
            .select_from(FireAlert)
            .where(FireAlert.alert_status == FIRE_ALERT_STATUS_OPEN)
            .where(FireAlert.severity == FIRE_ALERT_SEVERITY_CRITICAL)
        ) or 0

    def get_latest_alert_id(self) -> int | None:
        return self._db.scalar(select(func.max(FireAlert.alert_id)))

    def get_last_changed_at(self) -> datetime | None:
        return self._db.scalar(select(func.max(FireAlert.updated_at)))
