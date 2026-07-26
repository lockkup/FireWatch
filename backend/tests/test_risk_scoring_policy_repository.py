import inspect

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError

from app.core.constants import RISK_SCORING_POLICY_ACTIVE_SLOT_VALUE
from app.models.risk_scoring_policy import RiskScoringPolicyBandRecord, RiskScoringPolicyRecord
from app.repositories.risk_scoring_policy_repository import RiskScoringPolicyRepository

# ---- Repository tests only. FakeSession below is a lightweight,
# purpose-built in-memory stand-in for sqlalchemy.orm.Session: no real
# engine, no real database connection, no SQLite, no MySQL, no Docker --
# matching the established convention in tests/test_burn_permission_repository.py
# and tests/test_hotspot_repository.py. It manually reproduces
# active_policy_slot's generated-column behavior (1 when is_active,
# else None) on every flush, since a fake session has no real MySQL
# GENERATED ALWAYS AS (...) expression to evaluate.


def _compute_active_slot(is_active: bool) -> int | None:
    return RISK_SCORING_POLICY_ACTIVE_SLOT_VALUE if is_active else None


class FakeSession:
    def __init__(self) -> None:
        self.commit_count = 0
        self.rollback_count = 0
        self._pending: list = []
        self._policies: dict[int, RiskScoringPolicyRecord] = {}
        self._bands: dict[int, RiskScoringPolicyBandRecord] = {}
        self._next_policy_id = 1
        self._next_band_id = 1

    def add(self, obj) -> None:
        self._pending.append(obj)

    def flush(self) -> None:
        for obj in list(self._pending):
            if isinstance(obj, RiskScoringPolicyRecord):
                obj.active_policy_slot = _compute_active_slot(bool(obj.is_active))
                for other in self._policies.values():
                    if other.policy_id == obj.policy_id:
                        continue
                    if obj.active_policy_slot is not None and other.active_policy_slot == obj.active_policy_slot:
                        self._pending.remove(obj)
                        raise IntegrityError(
                            "UPDATE risk_scoring_policy ...",
                            {},
                            Exception("Duplicate entry for key 'uq_risk_scoring_policy_active_slot'"),
                        )
                    if other.policy_version == obj.policy_version:
                        self._pending.remove(obj)
                        raise IntegrityError(
                            "INSERT INTO risk_scoring_policy ...",
                            {},
                            Exception("Duplicate entry for key 'uq_risk_scoring_policy_version'"),
                        )
                if obj.policy_id is None:
                    obj.policy_id = self._next_policy_id
                    self._next_policy_id += 1
                self._policies[obj.policy_id] = obj
                self._pending.remove(obj)
            elif isinstance(obj, RiskScoringPolicyBandRecord):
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

    def commit(self) -> None:
        self.commit_count += 1

    def rollback(self) -> None:
        self.rollback_count += 1
        self._pending.clear()


def _policy(**overrides) -> RiskScoringPolicyRecord:
    defaults = dict(
        policy_version="test-v1",
        score_min=0,
        score_max=100,
        permanent_source_adjustment=-30,
        burn_permission_adjustment=-20,
        is_active=False,
    )
    defaults.update(overrides)
    return RiskScoringPolicyRecord(**defaults)


def _band(policy_id: int, **overrides) -> RiskScoringPolicyBandRecord:
    defaults = dict(policy_id=policy_id, band_name="low", min_score=0, max_score=29)
    defaults.update(overrides)
    return RiskScoringPolicyBandRecord(**defaults)


# ---- reads ----------------------------------------------------------------


def test_get_by_id_returns_none_when_absent():
    session_store = FakeSession()
    repository = RiskScoringPolicyRepository(session_store)
    assert repository.get_by_id(999) is None


def test_get_by_id_returns_existing_row():
    session_store = FakeSession()
    repository = RiskScoringPolicyRepository(session_store)
    record = repository.add_policy(_policy())
    assert repository.get_by_id(record.policy_id) is record


def test_get_by_version_returns_existing_row():
    session_store = FakeSession()
    repository = RiskScoringPolicyRepository(session_store)
    record = repository.add_policy(_policy(policy_version="phase3a-v1"))
    assert repository.get_by_version("phase3a-v1") is record


def test_get_by_version_returns_none_when_absent():
    session_store = FakeSession()
    repository = RiskScoringPolicyRepository(session_store)
    assert repository.get_by_version("does-not-exist") is None


def test_get_active_returns_none_when_no_policy_active():
    session_store = FakeSession()
    repository = RiskScoringPolicyRepository(session_store)
    repository.add_policy(_policy(is_active=False))
    assert repository.get_active() is None


def test_get_active_returns_the_active_policy():
    session_store = FakeSession()
    repository = RiskScoringPolicyRepository(session_store)
    repository.add_policy(_policy(policy_version="inactive-v1", is_active=False))
    active = repository.add_policy(_policy(policy_version="active-v1", is_active=True))
    assert repository.get_active() is active


def test_get_active_uses_active_policy_slot_not_is_active_column():
    source = inspect.getsource(RiskScoringPolicyRepository.get_active)
    assert "active_policy_slot" in source
    assert "is_active ==" not in source
    assert "is_active.is_" not in source


def test_get_active_for_update_uses_active_policy_slot():
    source = inspect.getsource(RiskScoringPolicyRepository.get_active_for_update)
    assert "active_policy_slot" in source
    assert "is_active ==" not in source


def test_list_bands_orders_by_min_max_band_id():
    session_store = FakeSession()
    repository = RiskScoringPolicyRepository(session_store)
    policy = repository.add_policy(_policy())
    repository.add_band(_band(policy.policy_id, band_name="critical", min_score=85, max_score=100))
    repository.add_band(_band(policy.policy_id, band_name="low", min_score=0, max_score=29))
    repository.add_band(_band(policy.policy_id, band_name="watch", min_score=30, max_score=49))

    bands = repository.list_bands(policy.policy_id)

    assert [b.band_name for b in bands] == ["low", "watch", "critical"]


def test_list_bands_only_returns_bands_for_the_requested_policy():
    session_store = FakeSession()
    repository = RiskScoringPolicyRepository(session_store)
    policy_one = repository.add_policy(_policy(policy_version="v1"))
    policy_two = repository.add_policy(_policy(policy_version="v2"))
    repository.add_band(_band(policy_one.policy_id, band_name="low"))
    repository.add_band(_band(policy_two.policy_id, band_name="watch", min_score=30, max_score=49))

    bands = repository.list_bands(policy_one.policy_id)

    assert [b.band_name for b in bands] == ["low"]


# ---- locked reads emit FOR UPDATE ---------------------------------------


def test_get_by_id_for_update_statement_uses_with_for_update():
    source = inspect.getsource(RiskScoringPolicyRepository.get_by_id_for_update)
    assert ".with_for_update()" in source


def test_get_active_for_update_statement_uses_with_for_update():
    source = inspect.getsource(RiskScoringPolicyRepository.get_active_for_update)
    assert ".with_for_update()" in source


def test_get_by_id_itself_never_calls_with_for_update():
    source = inspect.getsource(RiskScoringPolicyRepository.get_by_id)
    assert "with_for_update" not in source


def test_get_active_itself_never_calls_with_for_update():
    source = inspect.getsource(RiskScoringPolicyRepository.get_active)
    assert "with_for_update" not in source


def test_get_by_id_for_update_returns_matching_row():
    session_store = FakeSession()
    repository = RiskScoringPolicyRepository(session_store)
    record = repository.add_policy(_policy())
    assert repository.get_by_id_for_update(record.policy_id) is record


# ---- writes: flush-only, never commit/rollback --------------------------


def test_add_policy_flushes_but_never_commits_or_rolls_back():
    session_store = FakeSession()
    repository = RiskScoringPolicyRepository(session_store)
    record = repository.add_policy(_policy())
    assert record.policy_id is not None
    assert session_store.commit_count == 0
    assert session_store.rollback_count == 0


def test_add_band_flushes_but_never_commits_or_rolls_back():
    session_store = FakeSession()
    repository = RiskScoringPolicyRepository(session_store)
    policy = repository.add_policy(_policy())
    band = repository.add_band(_band(policy.policy_id))
    assert band.band_id is not None
    assert session_store.commit_count == 0
    assert session_store.rollback_count == 0


def test_set_active_flushes_but_never_commits_or_rolls_back():
    session_store = FakeSession()
    repository = RiskScoringPolicyRepository(session_store)
    record = repository.add_policy(_policy(is_active=False))
    repository.set_active(record, True)
    assert session_store.commit_count == 0
    assert session_store.rollback_count == 0


def test_set_active_applies_true():
    session_store = FakeSession()
    repository = RiskScoringPolicyRepository(session_store)
    record = repository.add_policy(_policy(is_active=False))
    repository.set_active(record, True)
    assert record.is_active is True


def test_set_active_applies_false_value_is_not_skipped():
    # A guard like `if is_active: record.is_active = is_active` would
    # silently skip a False value -- set_active() must apply it
    # unconditionally.
    session_store = FakeSession()
    repository = RiskScoringPolicyRepository(session_store)
    record = repository.add_policy(_policy(is_active=True))
    assert record.is_active is True

    repository.set_active(record, False)

    assert record.is_active is False


def test_set_active_source_assigns_unconditionally():
    import ast

    source = inspect.getsource(RiskScoringPolicyRepository.set_active)
    assert "record.is_active = is_active" in source

    tree = ast.parse(source.strip())
    function_def = tree.body[0]
    assert isinstance(function_def, ast.FunctionDef)
    body_statements = function_def.body
    # Skip the docstring (an Expr(Constant) leading statement) -- only
    # the executable statements matter for this check.
    if body_statements and isinstance(body_statements[0], ast.Expr):
        body_statements = body_statements[1:]
    assert not any(isinstance(stmt, ast.If) for stmt in body_statements)


# ---- no delete/hard-delete method of any kind ---------------------------


def test_repository_has_no_delete_method():
    forbidden_names = ("delete", "remove", "hard_delete", "purge")
    for name in forbidden_names:
        assert not hasattr(RiskScoringPolicyRepository, name)


# ---- uses SQLAlchemy 2.0 select() ----------------------------------------


def test_repository_module_uses_select_construct():
    import app.repositories.risk_scoring_policy_repository as module

    source = inspect.getsource(module)
    assert "from sqlalchemy import select" in source
    assert "db.query(" not in source


def test_get_by_id_builds_a_real_select_statement():
    session_store = FakeSession()
    repository = RiskScoringPolicyRepository(session_store)
    record = repository.add_policy(_policy())

    captured = {}
    original_scalar = session_store.scalar

    def capturing_scalar(stmt):
        captured["stmt"] = stmt
        return original_scalar(stmt)

    session_store.scalar = capturing_scalar
    repository.get_by_id(record.policy_id)

    assert captured["stmt"] is not None
    # A real, compilable Select object -- proves select() (not a raw
    # string or db.query()) is what the repository actually builds.
    compiled = select(RiskScoringPolicyRecord).where(
        RiskScoringPolicyRecord.policy_id == record.policy_id
    )
    assert type(captured["stmt"]) is type(compiled)
