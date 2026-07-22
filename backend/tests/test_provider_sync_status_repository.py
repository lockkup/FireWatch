from datetime import datetime, timedelta
from pathlib import Path

from app.models.provider_sync_status import ProviderSyncStatus
from app.repositories.provider_sync_status_repository import ProviderSyncStatusRepository

# ---- Repository tests only. FakeSession below is a lightweight,
# purpose-built in-memory stand-in for sqlalchemy.orm.Session: no real
# engine, no real database connection, no SQLite, no MySQL, no Docker.
#
# execute() recognizes the repository's three known UPDATE shapes by
# inspecting their compiled bound parameters (matching the compiled-params
# inspection technique already used elsewhere in this test suite, e.g.
# test_monitoring_area_endpoints.py's UserSession lookup) -- it is not a
# generic SQL evaluator, only enough to faithfully replicate try_claim's
# guarded condition, heartbeat's single-column update, and finalize's
# multi-column update.


class _FakeUpdateResult:
    def __init__(self, rowcount: int) -> None:
        self.rowcount = rowcount


class FakeSession:
    def __init__(self) -> None:
        self.commit_count = 0
        self.rollback_count = 0
        self._pending: list = []
        self._rows: dict[str, ProviderSyncStatus] = {}

    def add(self, obj) -> None:
        self._pending.append(obj)

    def flush(self) -> None:
        for obj in list(self._pending):
            if isinstance(obj, ProviderSyncStatus):
                # Simulate the model's server_default values -- a plain
                # Python-side ORM constructor call never applies
                # server_default (that only happens on a real INSERT).
                if obj.is_enabled is None:
                    obj.is_enabled = True
                if obj.is_running is None:
                    obj.is_running = False
                if obj.last_status is None:
                    obj.last_status = "never_run"
                if obj.consecutive_failures is None:
                    obj.consecutive_failures = 0
                if obj.updated_at is None:
                    obj.updated_at = datetime(2026, 1, 1, 0, 0, 0)
                self._rows[obj.provider] = obj
            self._pending.remove(obj)

    def scalar(self, stmt):
        entity = stmt.column_descriptions[0]["entity"]
        assert entity is ProviderSyncStatus
        where = stmt.whereclause
        value = where.right.value
        return self._rows.get(value)

    def execute(self, stmt):
        compiled = stmt.compile()
        params = compiled.params
        provider = params["provider_1"]
        row = self._rows.get(provider)
        if row is None:
            return _FakeUpdateResult(rowcount=0)

        if "updated_at_1" in params:
            # try_claim(): guarded conditional UPDATE -- succeeds only if
            # idle or stale, exactly mirroring the real WHERE clause.
            stale_before = params["updated_at_1"]
            can_claim = (row.is_running is False) or (row.updated_at < stale_before)
            if not can_claim:
                return _FakeUpdateResult(rowcount=0)
            row.is_running = params["is_running"]
            row.last_attempt_at = params["last_attempt_at"]
            row.updated_at = params["updated_at"]
            return _FakeUpdateResult(rowcount=1)

        set_keys = set(params.keys()) - {"provider_1"}
        if set_keys == {"updated_at"}:
            # heartbeat(): unconditional single-column update.
            row.updated_at = params["updated_at"]
            return _FakeUpdateResult(rowcount=1)

        # finalize(): unconditional multi-column update.
        row.is_running = params["is_running"]
        row.last_status = params["last_status"]
        row.last_success_at = params["last_success_at"]
        row.consecutive_failures = params["consecutive_failures"]
        row.next_scheduled_at = params["next_scheduled_at"]
        row.updated_at = params["updated_at"]
        return _FakeUpdateResult(rowcount=1)

    def commit(self) -> None:
        self.commit_count += 1

    def rollback(self) -> None:
        self.rollback_count += 1
        self._pending.clear()


def _seed_row(fake_db: FakeSession, **overrides) -> ProviderSyncStatus:
    defaults = dict(
        provider="NASA_FIRMS",
        is_enabled=True,
        is_running=False,
        last_attempt_at=None,
        last_success_at=None,
        last_status="never_run",
        consecutive_failures=0,
        next_scheduled_at=None,
        updated_at=datetime(2026, 1, 1, 0, 0, 0),
    )
    defaults.update(overrides)
    row = ProviderSyncStatus(**defaults)
    fake_db._rows[row.provider] = row
    return row


# ---- initialization ----------------------------------------------------


def test_initialize_creates_row_when_absent():
    fake_db = FakeSession()
    repo = ProviderSyncStatusRepository(fake_db)

    row = repo.initialize_if_absent("NASA_FIRMS")

    assert row.provider == "NASA_FIRMS"
    assert row.is_running is False
    assert row.last_status == "never_run"
    assert row.consecutive_failures == 0


def test_initialize_preserves_existing_row():
    fake_db = FakeSession()
    existing = _seed_row(fake_db, consecutive_failures=3, last_status="failed")
    repo = ProviderSyncStatusRepository(fake_db)

    row = repo.initialize_if_absent("NASA_FIRMS")

    assert row is existing
    assert row.consecutive_failures == 3
    assert row.last_status == "failed"


# ---- atomic claim / stale recovery ------------------------------------------


def test_idle_claim_succeeds():
    fake_db = FakeSession()
    _seed_row(fake_db, is_running=False, updated_at=datetime(2026, 1, 1, 10, 0))
    repo = ProviderSyncStatusRepository(fake_db)
    now = datetime(2026, 1, 1, 10, 30)
    stale_before = now - timedelta(minutes=90)

    claimed = repo.try_claim("NASA_FIRMS", now=now, stale_before=stale_before)

    assert claimed is True
    row = fake_db._rows["NASA_FIRMS"]
    assert row.is_running is True
    assert row.last_attempt_at == now
    assert row.updated_at == now


def test_active_non_stale_claim_rejected():
    fake_db = FakeSession()
    _seed_row(fake_db, is_running=True, updated_at=datetime(2026, 1, 1, 10, 25))
    repo = ProviderSyncStatusRepository(fake_db)
    now = datetime(2026, 1, 1, 10, 30)
    stale_before = now - timedelta(minutes=90)  # 09:00 -- row's 10:25 heartbeat is fresh

    claimed = repo.try_claim("NASA_FIRMS", now=now, stale_before=stale_before)

    assert claimed is False
    row = fake_db._rows["NASA_FIRMS"]
    assert row.is_running is True  # untouched
    assert row.last_attempt_at is None  # untouched


def test_stale_claim_is_recovered():
    fake_db = FakeSession()
    _seed_row(fake_db, is_running=True, updated_at=datetime(2026, 1, 1, 6, 0))
    repo = ProviderSyncStatusRepository(fake_db)
    now = datetime(2026, 1, 1, 10, 30)
    stale_before = now - timedelta(minutes=90)  # 09:00 -- row's 06:00 heartbeat is stale

    claimed = repo.try_claim("NASA_FIRMS", now=now, stale_before=stale_before)

    assert claimed is True
    row = fake_db._rows["NASA_FIRMS"]
    assert row.is_running is True
    assert row.last_attempt_at == now


def test_exact_threshold_boundary_is_not_yet_stale():
    # updated_at exactly equal to stale_before must NOT be claimable --
    # the comparison is strictly "older than" (<), never "<=".
    fake_db = FakeSession()
    stale_before = datetime(2026, 1, 1, 9, 0)
    _seed_row(fake_db, is_running=True, updated_at=stale_before)
    repo = ProviderSyncStatusRepository(fake_db)
    now = datetime(2026, 1, 1, 10, 30)

    claimed = repo.try_claim("NASA_FIRMS", now=now, stale_before=stale_before)

    assert claimed is False


def test_one_microsecond_past_the_threshold_is_stale():
    fake_db = FakeSession()
    stale_before = datetime(2026, 1, 1, 9, 0)
    _seed_row(fake_db, is_running=True, updated_at=stale_before - timedelta(microseconds=1))
    repo = ProviderSyncStatusRepository(fake_db)
    now = datetime(2026, 1, 1, 10, 30)

    claimed = repo.try_claim("NASA_FIRMS", now=now, stale_before=stale_before)

    assert claimed is True


def test_claim_against_missing_provider_returns_false():
    fake_db = FakeSession()
    repo = ProviderSyncStatusRepository(fake_db)
    now = datetime(2026, 1, 1, 10, 30)

    claimed = repo.try_claim("NASA_FIRMS", now=now, stale_before=now - timedelta(minutes=90))

    assert claimed is False


# ---- heartbeat -----------------------------------------------------------


def test_heartbeat_updates_timestamp_only():
    fake_db = FakeSession()
    row = _seed_row(fake_db, is_running=True, last_status="never_run", consecutive_failures=2)
    repo = ProviderSyncStatusRepository(fake_db)
    new_time = datetime(2026, 1, 1, 11, 0)

    repo.heartbeat("NASA_FIRMS", now=new_time)

    assert row.updated_at == new_time
    assert row.is_running is True  # untouched
    assert row.last_status == "never_run"  # untouched
    assert row.consecutive_failures == 2  # untouched


# ---- finalize -------------------------------------------------------------


def test_finalize_success():
    fake_db = FakeSession()
    row = _seed_row(fake_db, is_running=True, consecutive_failures=2)
    repo = ProviderSyncStatusRepository(fake_db)
    now = datetime(2026, 1, 1, 12, 0)

    repo.finalize(
        "NASA_FIRMS",
        last_status="success",
        now=now,
        last_success_at=now,
        consecutive_failures=0,
        next_scheduled_at=now + timedelta(minutes=30),
    )

    assert row.is_running is False
    assert row.last_status == "success"
    assert row.last_success_at == now
    assert row.consecutive_failures == 0
    assert row.next_scheduled_at == now + timedelta(minutes=30)
    assert row.updated_at == now


def test_finalize_partial_failure():
    fake_db = FakeSession()
    row = _seed_row(fake_db, is_running=True)
    repo = ProviderSyncStatusRepository(fake_db)
    now = datetime(2026, 1, 1, 12, 0)

    repo.finalize(
        "NASA_FIRMS",
        last_status="partial_failure",
        now=now,
        last_success_at=now,
        consecutive_failures=0,
        next_scheduled_at=now + timedelta(minutes=30),
    )

    assert row.is_running is False
    assert row.last_status == "partial_failure"
    assert row.last_success_at == now
    assert row.consecutive_failures == 0


def test_finalize_total_failure_preserves_last_success_at_and_increments_failures():
    fake_db = FakeSession()
    previous_success = datetime(2025, 12, 31, 8, 0)
    row = _seed_row(
        fake_db, is_running=True, last_success_at=previous_success, consecutive_failures=1
    )
    repo = ProviderSyncStatusRepository(fake_db)
    now = datetime(2026, 1, 1, 12, 0)

    repo.finalize(
        "NASA_FIRMS",
        last_status="failed",
        now=now,
        last_success_at=previous_success,
        consecutive_failures=2,
        next_scheduled_at=now + timedelta(minutes=30),
    )

    assert row.is_running is False
    assert row.last_status == "failed"
    assert row.last_success_at == previous_success  # unchanged
    assert row.consecutive_failures == 2


def test_finalize_no_op_success_leaves_previous_last_success_at_untouched():
    fake_db = FakeSession()
    previous_success = datetime(2025, 12, 31, 8, 0)
    row = _seed_row(fake_db, is_running=True, last_success_at=previous_success)
    repo = ProviderSyncStatusRepository(fake_db)
    now = datetime(2026, 1, 1, 12, 0)

    repo.finalize(
        "NASA_FIRMS",
        last_status="success",
        now=now,
        last_success_at=previous_success,  # no unit actually succeeded this cycle
        consecutive_failures=0,
        next_scheduled_at=now + timedelta(minutes=30),
    )

    assert row.is_running is False
    assert row.last_status == "success"
    assert row.last_success_at == previous_success


def test_finalize_always_clears_is_running():
    fake_db = FakeSession()
    row = _seed_row(fake_db, is_running=True)
    repo = ProviderSyncStatusRepository(fake_db)
    now = datetime(2026, 1, 1, 12, 0)

    repo.finalize(
        "NASA_FIRMS",
        last_status="failed",
        now=now,
        last_success_at=None,
        consecutive_failures=1,
        next_scheduled_at=now + timedelta(minutes=30),
    )

    assert row.is_running is False


# ---- transaction discipline / SQLAlchemy 2.x usage -------------------------


def test_repository_never_calls_commit_or_rollback():
    fake_db = FakeSession()
    repo = ProviderSyncStatusRepository(fake_db)
    now = datetime(2026, 1, 1, 12, 0)

    repo.initialize_if_absent("NASA_FIRMS")
    repo.try_claim("NASA_FIRMS", now=now, stale_before=now - timedelta(minutes=90))
    repo.heartbeat("NASA_FIRMS", now=now)
    repo.finalize(
        "NASA_FIRMS",
        last_status="success",
        now=now,
        last_success_at=now,
        consecutive_failures=0,
        next_scheduled_at=now + timedelta(minutes=30),
    )

    assert fake_db.commit_count == 0
    assert fake_db.rollback_count == 0


def test_repository_uses_sqlalchemy_2x_select_and_update_no_legacy_query():
    source = (
        Path(__file__).resolve().parent.parent
        / "app"
        / "repositories"
        / "provider_sync_status_repository.py"
    ).read_text(encoding="utf-8")

    assert "db.query(" not in source
    assert ".query(" not in source
    assert "select(" in source
    assert "update(" in source
    assert "commit()" not in source
    assert "rollback()" not in source
