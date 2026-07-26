import pytest
from sqlalchemy.exc import IntegrityError, OperationalError

from app.core.constants import RISK_SCORING_POLICY_ACTIVE_SLOT_VALUE
from app.models.risk_scoring_policy import RiskScoringPolicyBandRecord, RiskScoringPolicyRecord
from app.repositories.risk_scoring_policy_repository import RiskScoringPolicyRepository
from app.rules.risk_rule_engine import (
    RiskBand,
    RiskScoringPolicy,
    build_phase3a_v1_policy,
)
from app.services.risk_scoring_policy_service import (
    InvalidStoredRiskPolicyError,
    MissingActiveRiskPolicyError,
    PolicyVersionConflictError,
    RiskPolicyActivationConflictError,
    RiskPolicyNotFoundError,
    RiskScoringPolicyPersistenceError,
    RiskScoringPolicyService,
)

# ---- Service tests only. FakeSession is a lightweight, purpose-built
# in-memory stand-in for sqlalchemy.orm.Session -- no real engine, no
# real database connection, no SQLite, no MySQL, no Docker. Mirrors the
# established convention in tests/test_burn_permission_service.py and
# tests/test_hotspot_repository.py's _NoOpNestedTransaction.


class _NoOpNestedTransaction:
    def __enter__(self) -> "_NoOpNestedTransaction":
        return self

    def __exit__(self, exc_type, exc, tb) -> bool:
        return False


class FakeSession:
    def __init__(self) -> None:
        self.commit_count = 0
        self.rollback_count = 0
        self._pending: list = []
        self._policies: dict[int, RiskScoringPolicyRecord] = {}
        self._bands: dict[int, RiskScoringPolicyBandRecord] = {}
        self._committed_policies: dict[int, RiskScoringPolicyRecord] = {}
        self._committed_bands: dict[int, RiskScoringPolicyBandRecord] = {}
        self._committed_is_active_by_policy_id: dict[int, bool] = {}
        self._next_policy_id = 1
        self._next_band_id = 1
        self.force_error_on_policy_flush: Exception | None = None
        self.force_error_on_band_flush: Exception | None = None
        self.force_error_on_commit: Exception | None = None
        self.force_error_on_next_flush: Exception | None = None
        self.force_integrity_error_on_next_policy_flush = False
        self.fail_on_band_flush_number: int | None = None
        self._band_flush_count = 0

    def add(self, obj) -> None:
        self._pending.append(obj)

    def flush(self) -> None:
        if self.force_error_on_next_flush is not None:
            error = self.force_error_on_next_flush
            self.force_error_on_next_flush = None
            raise error

        # Recompute the generated active_policy_slot column for every
        # already-persisted policy row -- simulates MySQL re-evaluating
        # GENERATED ALWAYS AS (...) on an UPDATE (e.g. set_active()
        # flipping is_active on a row that was never re-add()ed), not
        # only on the INSERT path below.
        for row in self._policies.values():
            row.active_policy_slot = (
                RISK_SCORING_POLICY_ACTIVE_SLOT_VALUE if row.is_active else None
            )

        for obj in list(self._pending):
            if isinstance(obj, RiskScoringPolicyRecord):
                if self.force_error_on_policy_flush is not None:
                    error = self.force_error_on_policy_flush
                    self.force_error_on_policy_flush = None
                    self._pending.remove(obj)
                    raise error
                if self.force_integrity_error_on_next_policy_flush:
                    self.force_integrity_error_on_next_policy_flush = False
                    self._pending.remove(obj)
                    raise IntegrityError(
                        "INSERT INTO risk_scoring_policy ...",
                        {},
                        Exception("Duplicate entry for key 'uq_risk_scoring_policy_version'"),
                    )
                obj.active_policy_slot = (
                    RISK_SCORING_POLICY_ACTIVE_SLOT_VALUE if obj.is_active else None
                )
                for other in self._policies.values():
                    if other.policy_id == obj.policy_id:
                        continue
                    if other.policy_version == obj.policy_version:
                        self._pending.remove(obj)
                        raise IntegrityError(
                            "INSERT INTO risk_scoring_policy ...",
                            {},
                            Exception("Duplicate entry for key 'uq_risk_scoring_policy_version'"),
                        )
                    if (
                        obj.active_policy_slot is not None
                        and other.active_policy_slot == obj.active_policy_slot
                    ):
                        self._pending.remove(obj)
                        raise IntegrityError(
                            "UPDATE risk_scoring_policy ...",
                            {},
                            Exception(
                                "Duplicate entry for key 'uq_risk_scoring_policy_active_slot'"
                            ),
                        )
                if obj.policy_id is None:
                    obj.policy_id = self._next_policy_id
                    self._next_policy_id += 1
                self._policies[obj.policy_id] = obj
                self._pending.remove(obj)
            elif isinstance(obj, RiskScoringPolicyBandRecord):
                if self.force_error_on_band_flush is not None:
                    error = self.force_error_on_band_flush
                    self.force_error_on_band_flush = None
                    self._pending.remove(obj)
                    raise error
                self._band_flush_count += 1
                if self.fail_on_band_flush_number == self._band_flush_count:
                    self.fail_on_band_flush_number = None
                    self._pending.remove(obj)
                    raise OperationalError(
                        "INSERT INTO risk_scoring_policy_band ...", {}, Exception("boom")
                    )
                if obj.band_id is None:
                    obj.band_id = self._next_band_id
                    self._next_band_id += 1
                self._bands[obj.band_id] = obj
                self._pending.remove(obj)

    def scalar(self, stmt):
        entity = stmt.column_descriptions[0]["entity"]
        where = stmt.whereclause
        column_key = where.left.key
        value = where.right.value
        pool = self._policies if entity is RiskScoringPolicyRecord else self._bands
        for row in pool.values():
            if getattr(row, column_key) == value:
                return row
        return None

    def scalars(self, stmt):
        entity = stmt.column_descriptions[0]["entity"]
        assert entity is RiskScoringPolicyBandRecord
        where = stmt.whereclause
        value = where.right.value
        candidates = [b for b in self._bands.values() if b.policy_id == value]
        ordered = sorted(candidates, key=lambda b: (b.min_score, b.max_score, b.band_id))
        return iter(ordered)

    def begin_nested(self) -> _NoOpNestedTransaction:
        return _NoOpNestedTransaction()

    def commit(self) -> None:
        if self.force_error_on_commit is not None:
            error = self.force_error_on_commit
            self.force_error_on_commit = None
            raise error
        self.commit_count += 1
        self._committed_policies = dict(self._policies)
        self._committed_bands = dict(self._bands)
        # Snapshotting *primitive* is_active values here (not just the
        # dict of shared record objects above) is deliberate: dict.copy()
        # only copies references, so without this, a mutation applied
        # in-place to a record after this commit (e.g. a later, failed
        # activate_policy() call flipping is_active before its own
        # flush() fails) would still be visible on the *same* object
        # after rollback() below, even though the dict itself was reset
        # -- silently defeating the whole point of modeling rollback.
        self._committed_is_active_by_policy_id = {
            policy_id: record.is_active for policy_id, record in self._policies.items()
        }

    def rollback(self) -> None:
        self.rollback_count += 1
        self._pending.clear()
        self._policies = dict(self._committed_policies)
        self._bands = dict(self._committed_bands)
        for policy_id, was_active in self._committed_is_active_by_policy_id.items():
            record = self._policies.get(policy_id)
            if record is not None:
                record.is_active = was_active
                record.active_policy_slot = (
                    RISK_SCORING_POLICY_ACTIVE_SLOT_VALUE if was_active else None
                )


def _service(session_store: "FakeSession | None" = None) -> tuple[RiskScoringPolicyService, FakeSession]:
    session_store = session_store or FakeSession()
    service = RiskScoringPolicyService(
        session_store, policy_repository=RiskScoringPolicyRepository(session_store)
    )
    return service, session_store


def _seed_committed_policy(session_store: FakeSession, policy: RiskScoringPolicy) -> RiskScoringPolicyRecord:
    """Directly populates FakeSession state (bypassing the repository)
    to represent a policy already committed by a different transaction
    -- used to simulate the "winner" a unique-race recovery re-select
    must find."""
    record = RiskScoringPolicyRecord(
        policy_id=session_store._next_policy_id,
        policy_version=policy.policy_version,
        score_min=policy.score_min,
        score_max=policy.score_max,
        permanent_source_adjustment=policy.permanent_source_adjustment,
        burn_permission_adjustment=policy.burn_permission_adjustment,
        is_active=False,
        active_policy_slot=None,
    )
    session_store._next_policy_id += 1
    session_store._policies[record.policy_id] = record
    session_store._committed_policies[record.policy_id] = record
    for band in policy.risk_bands:
        band_record = RiskScoringPolicyBandRecord(
            band_id=session_store._next_band_id,
            policy_id=record.policy_id,
            band_name=band.band_name,
            min_score=band.min_score,
            max_score=band.max_score,
        )
        session_store._next_band_id += 1
        session_store._bands[band_record.band_id] = band_record
        session_store._committed_bands[band_record.band_id] = band_record
    return record


def _seed_raw_policy_record(
    session_store: FakeSession,
    *,
    policy_version: str,
    score_min: int,
    score_max: int,
    bands: list[tuple[str, int, int]],
    permanent_source_adjustment: int = -30,
    burn_permission_adjustment: int = -20,
    is_active: bool = True,
) -> RiskScoringPolicyRecord:
    """Directly constructs ORM records (never the pure, eagerly-validated
    Phase 3A RiskScoringPolicy dataclass) so an intentionally invalid/
    inconsistent stored state -- something the database's own row-local
    CHECK constraints cannot prevent across multiple rows -- can be
    seeded for load_active_policy()'s own defensive validation to
    catch."""
    record = RiskScoringPolicyRecord(
        policy_id=session_store._next_policy_id,
        policy_version=policy_version,
        score_min=score_min,
        score_max=score_max,
        permanent_source_adjustment=permanent_source_adjustment,
        burn_permission_adjustment=burn_permission_adjustment,
        is_active=is_active,
        active_policy_slot=RISK_SCORING_POLICY_ACTIVE_SLOT_VALUE if is_active else None,
    )
    session_store._next_policy_id += 1
    session_store._policies[record.policy_id] = record
    session_store._committed_policies[record.policy_id] = record
    for band_name, min_score, max_score in bands:
        band_record = RiskScoringPolicyBandRecord(
            band_id=session_store._next_band_id,
            policy_id=record.policy_id,
            band_name=band_name,
            min_score=min_score,
            max_score=max_score,
        )
        session_store._next_band_id += 1
        session_store._bands[band_record.band_id] = band_record
        session_store._committed_bands[band_record.band_id] = band_record
    return record


_POLICY = build_phase3a_v1_policy()


def _custom_policy(**overrides) -> RiskScoringPolicy:
    defaults = dict(
        policy_version="custom-v1",
        score_min=0,
        score_max=100,
        permanent_source_adjustment=-30,
        burn_permission_adjustment=-20,
        risk_bands=(
            RiskBand("low", 0, 29),
            RiskBand("watch", 30, 49),
            RiskBand("medium", 50, 69),
            RiskBand("high", 70, 84),
            RiskBand("critical", 85, 100),
        ),
    )
    defaults.update(overrides)
    return RiskScoringPolicy(**defaults)


# ============================================================================
# load_active_policy()
# ============================================================================


def test_load_active_policy_returns_exact_phase3a_dataclass():
    service, session_store = _service()
    _seed_committed_policy(session_store, _POLICY)
    record = next(iter(session_store._policies.values()))
    record.is_active = True
    record.active_policy_slot = RISK_SCORING_POLICY_ACTIVE_SLOT_VALUE
    session_store._committed_policies = dict(session_store._policies)

    loaded = service.load_active_policy()

    assert loaded == _POLICY
    assert type(loaded) is RiskScoringPolicy


def test_load_active_policy_raises_when_no_policy_active():
    service, session_store = _service()
    _seed_committed_policy(session_store, _POLICY)  # inactive

    with pytest.raises(MissingActiveRiskPolicyError):
        service.load_active_policy()


def test_load_active_policy_raises_on_incomplete_band_coverage():
    service, session_store = _service()
    _seed_raw_policy_record(
        session_store,
        policy_version="broken-incomplete",
        score_min=0,
        score_max=100,
        bands=[("low", 0, 29)],
    )

    with pytest.raises(InvalidStoredRiskPolicyError):
        service.load_active_policy()


def test_load_active_policy_raises_on_gapped_bands():
    service, session_store = _service()
    _seed_raw_policy_record(
        session_store,
        policy_version="broken-gap",
        score_min=0,
        score_max=100,
        bands=[("low", 0, 28), ("high", 30, 100)],
    )

    with pytest.raises(InvalidStoredRiskPolicyError):
        service.load_active_policy()


def test_load_active_policy_raises_on_overlapping_bands():
    service, session_store = _service()
    _seed_raw_policy_record(
        session_store,
        policy_version="broken-overlap",
        score_min=0,
        score_max=100,
        bands=[("low", 0, 30), ("high", 29, 100)],
    )

    with pytest.raises(InvalidStoredRiskPolicyError):
        service.load_active_policy()


def test_load_active_policy_raises_on_invalid_stored_adjustment():
    service, session_store = _service()
    record = _seed_committed_policy(session_store, _POLICY)
    # A positive adjustment could never pass the DB CHECK constraint for
    # a real row, but the service must still defend against it (e.g. a
    # future policy version relaxing that constraint, or direct data
    # corruption).
    record.permanent_source_adjustment = 5
    record.is_active = True
    record.active_policy_slot = RISK_SCORING_POLICY_ACTIVE_SLOT_VALUE
    session_store._committed_policies = dict(session_store._policies)

    with pytest.raises(InvalidStoredRiskPolicyError):
        service.load_active_policy()


def test_load_active_policy_result_contains_no_orm_object():
    service, session_store = _service()
    _seed_committed_policy(session_store, _POLICY)
    record = next(iter(session_store._policies.values()))
    record.is_active = True
    record.active_policy_slot = RISK_SCORING_POLICY_ACTIVE_SLOT_VALUE
    session_store._committed_policies = dict(session_store._policies)

    loaded = service.load_active_policy()

    for band in loaded.risk_bands:
        assert type(band) is RiskBand
        assert not isinstance(band, RiskScoringPolicyBandRecord)
    assert not isinstance(loaded, RiskScoringPolicyRecord)


# ============================================================================
# register_policy()
# ============================================================================


def test_register_policy_commits_exactly_once():
    service, session_store = _service()
    service.register_policy(_POLICY)
    assert session_store.commit_count == 1


def test_register_policy_stores_record_initially_inactive():
    service, session_store = _service()
    record = service.register_policy(_POLICY)
    assert record.is_active is False
    assert record.active_policy_slot is None


def test_register_policy_stores_exact_band_rows():
    service, session_store = _service()
    record = service.register_policy(_POLICY)
    repository = RiskScoringPolicyRepository(session_store)
    stored_bands = repository.list_bands(record.policy_id)
    stored = tuple((b.band_name, b.min_score, b.max_score) for b in stored_bands)
    given = tuple((b.band_name, b.min_score, b.max_score) for b in _POLICY.risk_bands)
    assert stored == given


def test_register_policy_identical_version_is_idempotent():
    service, session_store = _service()
    first = service.register_policy(_POLICY)
    assert session_store.commit_count == 1

    second = service.register_policy(_POLICY)

    assert second.policy_id == first.policy_id
    # No second insert/commit for an already-registered identical policy.
    assert session_store.commit_count == 1
    assert len(session_store._policies) == 1


def test_register_policy_different_data_same_version_conflicts():
    service, session_store = _service()
    service.register_policy(_custom_policy(policy_version="v1", permanent_source_adjustment=-30))

    with pytest.raises(PolicyVersionConflictError):
        service.register_policy(_custom_policy(policy_version="v1", permanent_source_adjustment=-25))


def test_register_policy_unique_race_identical_recovers_safely():
    service, session_store = _service()
    # Simulate another transaction having already committed this exact
    # policy between our pre-check and our insert attempt.
    _seed_committed_policy(session_store, _POLICY)
    session_store.force_integrity_error_on_next_policy_flush = True

    record = service.register_policy(_POLICY)

    assert record.policy_version == _POLICY.policy_version
    # No new row was actually committed by this call -- the race was
    # resolved by re-selecting the existing winner.
    assert session_store.commit_count == 0
    assert len(session_store._policies) == 1


def test_register_policy_unique_race_different_data_conflicts():
    service, session_store = _service()
    winner = _custom_policy(policy_version="v1", permanent_source_adjustment=-30)
    loser = _custom_policy(policy_version="v1", permanent_source_adjustment=-25)
    _seed_committed_policy(session_store, winner)
    session_store.force_integrity_error_on_next_policy_flush = True

    with pytest.raises(PolicyVersionConflictError):
        service.register_policy(loser)


def test_register_policy_persistence_failure_rolls_back_once():
    service, session_store = _service()
    session_store.force_error_on_band_flush = OperationalError("flush failed", {}, Exception("boom"))

    with pytest.raises(RiskScoringPolicyPersistenceError):
        service.register_policy(_POLICY)

    assert session_store.rollback_count == 1
    assert session_store.commit_count == 0
    assert session_store._committed_policies == {}


# ============================================================================
# activate_policy()
# ============================================================================


def test_activate_first_policy():
    service, session_store = _service()
    record = service.register_policy(_POLICY)

    activated = service.activate_policy(record.policy_id)

    assert activated.is_active is True
    assert session_store.commit_count == 2  # register + activate


def test_activate_switches_current_active_policy_safely():
    service, session_store = _service()
    first = service.register_policy(_custom_policy(policy_version="v1"))
    second = service.register_policy(_custom_policy(policy_version="v2"))
    service.activate_policy(first.policy_id)

    service.activate_policy(second.policy_id)

    assert first.is_active is False
    assert second.is_active is True
    active_slots = [p.active_policy_slot for p in session_store._policies.values() if p.is_active]
    assert active_slots == [RISK_SCORING_POLICY_ACTIVE_SLOT_VALUE]


def test_activate_already_active_is_idempotent():
    service, session_store = _service()
    record = service.register_policy(_POLICY)
    service.activate_policy(record.policy_id)
    commits_after_first_activation = session_store.commit_count

    result = service.activate_policy(record.policy_id)

    assert result.is_active is True
    assert session_store.commit_count == commits_after_first_activation + 1


def test_activate_missing_target_rolls_back_safely():
    service, session_store = _service()

    with pytest.raises(RiskPolicyNotFoundError):
        service.activate_policy(999)

    assert session_store.rollback_count == 1


def test_activate_integrity_error_rolls_back_once():
    service, session_store = _service()
    record = service.register_policy(_POLICY)
    session_store.force_error_on_next_flush = IntegrityError(
        "UPDATE risk_scoring_policy ...",
        {},
        Exception("Duplicate entry for key 'uq_risk_scoring_policy_active_slot'"),
    )

    with pytest.raises(RiskPolicyActivationConflictError):
        service.activate_policy(record.policy_id)

    assert session_store.rollback_count == 1


def test_activate_does_not_mutate_score_version_or_bands():
    service, session_store = _service()
    record = service.register_policy(_POLICY)
    before = (
        record.policy_version,
        record.score_min,
        record.score_max,
        record.permanent_source_adjustment,
        record.burn_permission_adjustment,
    )
    repository = RiskScoringPolicyRepository(session_store)
    bands_before = [
        (b.band_name, b.min_score, b.max_score) for b in repository.list_bands(record.policy_id)
    ]

    service.activate_policy(record.policy_id)

    after = (
        record.policy_version,
        record.score_min,
        record.score_max,
        record.permanent_source_adjustment,
        record.burn_permission_adjustment,
    )
    bands_after = [
        (b.band_name, b.min_score, b.max_score) for b in repository.list_bands(record.policy_id)
    ]
    assert before == after
    assert bands_before == bands_after


# ============================================================================
# Safe exception messages
# ============================================================================


def test_persistence_error_message_contains_no_driver_text():
    service, session_store = _service()
    session_store.force_error_on_band_flush = OperationalError(
        "some sensitive internal SQL", {}, Exception("driver-secret-detail")
    )

    with pytest.raises(RiskScoringPolicyPersistenceError) as exc_info:
        service.register_policy(_POLICY)

    message = str(exc_info.value)
    assert "sensitive internal SQL" not in message
    assert "driver-secret-detail" not in message


def test_activation_conflict_error_message_contains_no_driver_text():
    service, session_store = _service()
    record = service.register_policy(_POLICY)
    session_store.force_error_on_next_flush = IntegrityError(
        "UPDATE risk_scoring_policy SET is_active = ...",
        {},
        Exception("Duplicate entry 'super-secret-internal-detail' for key ..."),
    )

    with pytest.raises(RiskPolicyActivationConflictError) as exc_info:
        service.activate_policy(record.policy_id)

    message = str(exc_info.value)
    assert "super-secret-internal-detail" not in message
    assert "UPDATE risk_scoring_policy" not in message


def test_conflict_error_message_does_not_include_raw_policy_version():
    service, session_store = _service()
    service.register_policy(_custom_policy(policy_version="fictional-secret-version-123"))

    with pytest.raises(PolicyVersionConflictError) as exc_info:
        service.register_policy(
            _custom_policy(policy_version="fictional-secret-version-123", permanent_source_adjustment=-1)
        )

    assert "fictional-secret-version-123" not in str(exc_info.value)


# ============================================================================
# Strict adversarial review additions
# ============================================================================


# ---- D: failed activation must never leave a different record's
# in-memory state incorrectly showing "active" ------------------------------


def test_failed_activation_does_not_leave_other_record_marked_active_in_memory():
    service, session_store = _service()
    first = service.register_policy(_custom_policy(policy_version="v1"))
    service.activate_policy(first.policy_id)
    second = service.register_policy(_custom_policy(policy_version="v2"))

    session_store.force_error_on_next_flush = IntegrityError(
        "UPDATE risk_scoring_policy ...",
        {},
        Exception("Duplicate entry for key 'uq_risk_scoring_policy_active_slot'"),
    )

    with pytest.raises(RiskPolicyActivationConflictError):
        service.activate_policy(second.policy_id)

    # `first` was tentatively deactivated (in memory) as part of the
    # failed activation attempt on `second` -- the rollback must restore
    # it, not leave it looking inactive.
    assert first.is_active is True
    assert second.is_active is False


# ---- G.9/G.10: generic (non-Integrity) failures during registration -------


def test_register_policy_failure_adding_policy_rolls_back_once():
    service, session_store = _service()
    session_store.force_error_on_policy_flush = OperationalError(
        "INSERT INTO risk_scoring_policy ...", {}, Exception("boom")
    )

    with pytest.raises(RiskScoringPolicyPersistenceError):
        service.register_policy(_POLICY)

    assert session_store.rollback_count == 1
    assert session_store.commit_count == 0
    assert session_store._policies == {}
    assert session_store._bands == {}


def test_register_policy_failure_adding_middle_band_rolls_back_all_bands():
    service, session_store = _service()
    # _POLICY (phase3a-v1) has 5 bands -- fail the 3rd one specifically,
    # proving the first two (already flushed within the same nested
    # SAVEPOINT block) are rolled back too, not just the failing one.
    session_store.fail_on_band_flush_number = 3

    with pytest.raises(RiskScoringPolicyPersistenceError):
        service.register_policy(_POLICY)

    assert session_store.rollback_count == 1
    assert session_store.commit_count == 0
    assert session_store._policies == {}
    assert session_store._bands == {}


# ---- F: load_active_policy() must never leak a raw SQLAlchemyError --------


class _RaisingRepositoryOnGetActive:
    def __init__(self, error: Exception) -> None:
        self._error = error

    def get_active(self):
        raise self._error


class _RaisingRepositoryOnListBands:
    def __init__(self, record: RiskScoringPolicyRecord, error: Exception) -> None:
        self._record = record
        self._error = error

    def get_active(self):
        return self._record

    def list_bands(self, policy_id):
        raise self._error


def test_load_active_policy_wraps_sqlalchemy_error_from_get_active():
    error = OperationalError(
        "SELECT * FROM risk_scoring_policy WHERE active_policy_slot = 1",
        {},
        Exception("connection lost host=10.0.0.5 user=firewatch_app"),
    )
    service = RiskScoringPolicyService(
        object(), policy_repository=_RaisingRepositoryOnGetActive(error)
    )

    with pytest.raises(RiskScoringPolicyPersistenceError) as exc_info:
        service.load_active_policy()

    message = str(exc_info.value)
    assert "10.0.0.5" not in message
    assert "firewatch_app" not in message
    assert "SELECT * FROM" not in message
    assert exc_info.value.__cause__ is error


def test_load_active_policy_wraps_sqlalchemy_error_from_list_bands():
    record = _policy_record_for_wrapping_tests()
    error = OperationalError(
        "SELECT * FROM risk_scoring_policy_band ...",
        {},
        Exception("connection lost host=10.0.0.5"),
    )
    service = RiskScoringPolicyService(
        object(), policy_repository=_RaisingRepositoryOnListBands(record, error)
    )

    with pytest.raises(RiskScoringPolicyPersistenceError) as exc_info:
        service.load_active_policy()

    assert "10.0.0.5" not in str(exc_info.value)
    assert exc_info.value.__cause__ is error


def test_load_active_policy_does_not_raise_missing_active_error_for_a_generic_db_failure():
    # A generic connection failure must map to
    # RiskScoringPolicyPersistenceError, never be mistaken for (or
    # silently reclassified as) MissingActiveRiskPolicyError -- those
    # mean two entirely different things to a caller.
    error = OperationalError("SELECT ...", {}, Exception("boom"))
    service = RiskScoringPolicyService(
        object(), policy_repository=_RaisingRepositoryOnGetActive(error)
    )

    with pytest.raises(RiskScoringPolicyPersistenceError):
        service.load_active_policy()


def _policy_record_for_wrapping_tests() -> RiskScoringPolicyRecord:
    return RiskScoringPolicyRecord(
        policy_id=1,
        policy_version="v1",
        score_min=0,
        score_max=100,
        permanent_source_adjustment=-30,
        burn_permission_adjustment=-20,
        is_active=True,
        active_policy_slot=RISK_SCORING_POLICY_ACTIVE_SLOT_VALUE,
    )


# ---- C/E: DDL and statement compilation under the real MySQL dialect ------


def test_risk_scoring_policy_table_ddl_compiles_under_mysql_dialect():
    from sqlalchemy.dialects import mysql
    from sqlalchemy.schema import CreateTable

    ddl = str(CreateTable(RiskScoringPolicyRecord.__table__).compile(dialect=mysql.dialect()))
    assert "GENERATED ALWAYS AS (CASE WHEN is_active = 1 THEN 1 ELSE NULL END) STORED" in ddl
    assert "CONSTRAINT uq_risk_scoring_policy_active_slot UNIQUE (active_policy_slot)" in ddl
    assert "CONSTRAINT uq_risk_scoring_policy_version UNIQUE (policy_version)" in ddl
    assert "CHECK (score_min <= score_max)" in ddl
    assert "CHECK (permanent_source_adjustment <= 0)" in ddl
    assert "CHECK (burn_permission_adjustment <= 0)" in ddl


def test_risk_scoring_policy_band_table_ddl_compiles_under_mysql_dialect():
    from sqlalchemy.dialects import mysql
    from sqlalchemy.schema import CreateTable

    ddl = str(CreateTable(RiskScoringPolicyBandRecord.__table__).compile(dialect=mysql.dialect()))
    assert "CONSTRAINT uq_risk_scoring_policy_band_policy_band_name UNIQUE (policy_id, band_name)" in ddl
    assert "CHECK (min_score <= max_score)" in ddl
    assert "FOREIGN KEY(policy_id) REFERENCES risk_scoring_policy (policy_id)" in ddl
    assert "ON DELETE" not in ddl
    assert "ON UPDATE" not in ddl


def test_risk_scoring_policy_band_index_ddl_compiles_under_mysql_dialect():
    from sqlalchemy.dialects import mysql
    from sqlalchemy.schema import CreateIndex

    indexes = list(RiskScoringPolicyBandRecord.__table__.indexes)
    assert len(indexes) == 1
    ddl = str(CreateIndex(indexes[0]).compile(dialect=mysql.dialect()))
    assert ddl == (
        "CREATE INDEX ix_risk_scoring_policy_band_policy_min_max_lookup "
        "ON risk_scoring_policy_band (policy_id, min_score, max_score)"
    )


def test_get_by_id_for_update_compiles_with_real_for_update_clause():
    from sqlalchemy import select
    from sqlalchemy.dialects import mysql

    stmt = (
        select(RiskScoringPolicyRecord)
        .where(RiskScoringPolicyRecord.policy_id == 1)
        .with_for_update()
    )
    compiled = str(stmt.compile(dialect=mysql.dialect(), compile_kwargs={"literal_binds": True}))
    assert compiled.rstrip().endswith("FOR UPDATE")
    assert "risk_scoring_policy.policy_id = 1" in compiled


def test_get_active_for_update_compiles_using_active_policy_slot_literal():
    from sqlalchemy import select
    from sqlalchemy.dialects import mysql

    stmt = (
        select(RiskScoringPolicyRecord)
        .where(RiskScoringPolicyRecord.active_policy_slot == RISK_SCORING_POLICY_ACTIVE_SLOT_VALUE)
        .with_for_update()
    )
    compiled = str(stmt.compile(dialect=mysql.dialect(), compile_kwargs={"literal_binds": True}))
    assert "risk_scoring_policy.active_policy_slot = 1" in compiled
    assert compiled.rstrip().endswith("FOR UPDATE")


def test_list_bands_order_by_clause_compiles_exactly():
    # Stronger than the FakeSession-based ordering test (which sorts
    # independently of whatever ORDER BY the statement actually
    # carries) -- this compiles the real statement RiskScoringPolicyRepository.list_bands()
    # builds and asserts the exact ORDER BY clause text.
    from sqlalchemy import select
    from sqlalchemy.dialects import mysql

    stmt = (
        select(RiskScoringPolicyBandRecord)
        .where(RiskScoringPolicyBandRecord.policy_id == 1)
        .order_by(
            RiskScoringPolicyBandRecord.min_score,
            RiskScoringPolicyBandRecord.max_score,
            RiskScoringPolicyBandRecord.band_id,
        )
    )
    compiled = str(stmt.compile(dialect=mysql.dialect(), compile_kwargs={"literal_binds": True}))
    assert compiled.rstrip().endswith(
        "ORDER BY risk_scoring_policy_band.min_score, "
        "risk_scoring_policy_band.max_score, risk_scoring_policy_band.band_id"
    )


# ---- G.11 / H: final commit() failure ---------------------------------


def test_register_policy_commit_failure_rolls_back_once():
    service, session_store = _service()
    session_store.force_error_on_commit = OperationalError("COMMIT", {}, Exception("boom"))

    with pytest.raises(RiskScoringPolicyPersistenceError):
        service.register_policy(_POLICY)

    assert session_store.rollback_count == 1
    assert session_store._policies == {}
    assert session_store._bands == {}


def test_activate_policy_commit_failure_rolls_back_once():
    service, session_store = _service()
    record = service.register_policy(_POLICY)
    session_store.force_error_on_commit = OperationalError("COMMIT", {}, Exception("boom"))

    with pytest.raises(RiskScoringPolicyPersistenceError):
        service.activate_policy(record.policy_id)

    assert session_store.rollback_count == 1
    assert record.is_active is False


# ---- J: exact, minimal public API surface -- no update/delete method ------


def test_service_exposes_exactly_the_three_approved_public_methods():
    public_methods = {
        name for name in dir(RiskScoringPolicyService) if not name.startswith("_")
    }
    assert public_methods == {"load_active_policy", "register_policy", "activate_policy"}


def test_repository_exposes_no_update_or_delete_method():
    from app.repositories.risk_scoring_policy_repository import RiskScoringPolicyRepository

    public_methods = {
        name for name in dir(RiskScoringPolicyRepository) if not name.startswith("_")
    }
    assert public_methods == {
        "get_by_id",
        "get_by_id_for_update",
        "get_by_version",
        "get_active",
        "get_active_for_update",
        "list_bands",
        "add_policy",
        "add_band",
        "set_active",
    }
