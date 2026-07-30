"""Tests for process-local database Engine/sessionmaker reuse (Phase
6.1B1 -- Process-Local Database Engine and Session Factory Reuse).

Every test here monkeypatches app.core.database.create_engine and/or
app.core.database.sessionmaker with a lightweight spy -- never a real
SQLAlchemy Engine, never a real connection, never a real database, never
Docker, never an environment file (every Settings instance is built
with `_env_file=None`). The synthetic database URLs below are
syntactically valid firewatch_db targets that this test module never
attempts to connect to.
"""

import inspect
import re
from pathlib import Path
from unittest.mock import MagicMock

import pytest

import app.core.database as database
from app.core.config import Settings
from app.core.constants import REQUIRED_DATABASE_NAME
from app.core.database import (
    UnsafeDatabaseTargetError,
    get_db,
    get_engine,
    get_session_factory,
    parse_database_name,
)

VALID_URL_A = "mysql+pymysql://firewatch_app:synthetic-pw-a@127.0.0.1:3306/firewatch_db"
VALID_URL_B = "mysql+pymysql://firewatch_app:synthetic-pw-b@127.0.0.1:3307/firewatch_db"
VALID_URL_C = "mysql+pymysql://firewatch_app:synthetic-pw-c@10.0.0.5:3306/firewatch_db"


@pytest.fixture(autouse=True)
def _clear_database_resource_caches():
    database._cached_engine.cache_clear()
    database._cached_session_factory.cache_clear()
    yield
    database._cached_engine.cache_clear()
    database._cached_session_factory.cache_clear()


def _settings(*, database_url: str = VALID_URL_A, database_name: str = REQUIRED_DATABASE_NAME) -> Settings:
    return Settings(_env_file=None, DATABASE_NAME=database_name, DATABASE_URL=database_url)


def _install_fake_create_engine(monkeypatch):
    """Replaces create_engine with a spy returning a fresh MagicMock per
    call -- never a real Engine, so no real connection pool or socket is
    ever created."""
    calls = []

    def _fake_create_engine(url, **kwargs):
        engine = MagicMock(name=f"fake-engine-{len(calls)}")
        calls.append({"url": url, "kwargs": dict(kwargs), "engine": engine})
        return engine

    monkeypatch.setattr(database, "create_engine", _fake_create_engine)
    return calls


def _install_failing_then_ok_create_engine(monkeypatch, *, fail_times: int = 1):
    calls = []

    def _fake(url, **kwargs):
        calls.append(url)
        if len(calls) <= fail_times:
            raise RuntimeError("synthetic engine construction failure")
        return MagicMock()

    monkeypatch.setattr(database, "create_engine", _fake)
    return calls


def _install_sessionmaker_spy(monkeypatch):
    calls = []
    original = database.sessionmaker

    def _spy(*args, **kwargs):
        result = original(*args, **kwargs)
        calls.append(result)
        return result

    monkeypatch.setattr(database, "sessionmaker", _spy)
    return calls


def _code_only_source() -> str:
    source = Path(database.__file__).read_text(encoding="utf-8")
    return re.sub(r'""".*?"""', "", source, flags=re.DOTALL)


# =========================================================================
# Engine (items 1-20)
# =========================================================================


def test_first_valid_get_engine_call_invokes_create_engine_exactly_once(monkeypatch):
    calls = _install_fake_create_engine(monkeypatch)
    get_engine(_settings())
    assert len(calls) == 1


def test_repeated_same_target_call_returns_identical_engine_object(monkeypatch):
    _install_fake_create_engine(monkeypatch)
    settings = _settings()
    first = get_engine(settings)
    second = get_engine(settings)
    assert first is second


def test_repeated_same_target_call_does_not_call_create_engine_again(monkeypatch):
    calls = _install_fake_create_engine(monkeypatch)
    settings = _settings()
    get_engine(settings)
    get_engine(settings)
    get_engine(settings)
    assert len(calls) == 1


def test_same_url_and_database_name_share_one_cache_entry(monkeypatch):
    calls = _install_fake_create_engine(monkeypatch)
    first = get_engine(_settings())
    second = get_engine(_settings())  # a distinct Settings object, same values
    assert first is second
    assert len(calls) == 1


def test_different_validated_urls_create_different_engines(monkeypatch):
    calls = _install_fake_create_engine(monkeypatch)
    engine_a = get_engine(_settings(database_url=VALID_URL_A))
    engine_b = get_engine(_settings(database_url=VALID_URL_B))
    assert engine_a is not engine_b
    assert len(calls) == 2


def test_different_validated_target_identity_does_not_reuse_an_engine(monkeypatch):
    calls = _install_fake_create_engine(monkeypatch)
    engine_a = get_engine(_settings(database_url=VALID_URL_A))
    engine_c = get_engine(_settings(database_url=VALID_URL_C))
    assert engine_a is not engine_c
    assert len(calls) == 2


def test_pool_pre_ping_remains_passed_to_create_engine(monkeypatch):
    calls = _install_fake_create_engine(monkeypatch)
    get_engine(_settings())
    assert calls[0]["kwargs"] == {"pool_pre_ping": True}


def test_engine_construction_is_lazy_and_not_created_at_import(monkeypatch):
    calls = _install_fake_create_engine(monkeypatch)
    assert calls == []
    assert database._cached_engine.cache_info().currsize == 0


def test_unsafe_database_name_rejected_before_create_engine(monkeypatch):
    calls = _install_fake_create_engine(monkeypatch)
    with pytest.raises(UnsafeDatabaseTargetError):
        get_engine(_settings(database_name="guts_ess_db"))
    assert calls == []


def test_unsafe_url_database_rejected_before_create_engine(monkeypatch):
    calls = _install_fake_create_engine(monkeypatch)
    with pytest.raises(UnsafeDatabaseTargetError):
        get_engine(_settings(database_url="mysql+pymysql://firewatch_app:pw@127.0.0.1:3306/other_db"))
    assert calls == []


def test_malformed_url_rejected_before_create_engine(monkeypatch):
    calls = _install_fake_create_engine(monkeypatch)
    with pytest.raises(UnsafeDatabaseTargetError):
        get_engine(_settings(database_url="not-a-valid-url"))
    assert calls == []


def test_missing_url_rejected_before_create_engine(monkeypatch):
    calls = _install_fake_create_engine(monkeypatch)
    with pytest.raises(UnsafeDatabaseTargetError):
        get_engine(_settings(database_url=""))
    assert calls == []


def test_failed_engine_construction_is_not_cached(monkeypatch):
    calls = _install_failing_then_ok_create_engine(monkeypatch, fail_times=1)
    settings = _settings()
    with pytest.raises(RuntimeError):
        get_engine(settings)
    assert database._cached_engine.cache_info().currsize == 0


def test_retry_after_failed_construction_invokes_create_engine_again(monkeypatch):
    calls = _install_failing_then_ok_create_engine(monkeypatch, fail_times=1)
    settings = _settings()
    with pytest.raises(RuntimeError):
        get_engine(settings)
    engine = get_engine(settings)
    assert engine is not None
    assert len(calls) == 2


def test_database_url_never_leaks_in_malformed_url_rejection():
    with pytest.raises(UnsafeDatabaseTargetError) as excinfo:
        get_engine(_settings(database_url="not-a-valid-url"))
    assert "not-a-valid-url" not in str(excinfo.value)


def test_database_url_never_leaks_in_missing_url_rejection():
    with pytest.raises(UnsafeDatabaseTargetError) as excinfo:
        get_engine(_settings(database_url=""))
    assert VALID_URL_A not in str(excinfo.value)


def test_engine_cache_is_bounded():
    assert database._cached_engine.cache_info().maxsize == 8


def test_engine_cache_can_be_cleared_through_private_helper(monkeypatch):
    _install_fake_create_engine(monkeypatch)
    get_engine(_settings())
    assert database._cached_engine.cache_info().currsize == 1
    database._cached_engine.cache_clear()
    assert database._cached_engine.cache_info().currsize == 0


def test_engine_cache_clearing_causes_the_next_call_to_create_a_new_engine(monkeypatch):
    calls = _install_fake_create_engine(monkeypatch)
    settings = _settings()
    first = get_engine(settings)
    assert len(calls) == 1

    database._cached_engine.cache_clear()

    second = get_engine(settings)
    assert len(calls) == 2
    assert second is not first


def test_engine_construction_opens_no_connection(monkeypatch):
    _install_fake_create_engine(monkeypatch)
    engine = get_engine(_settings())
    engine.connect.assert_not_called()
    engine.raw_connection.assert_not_called()


# =========================================================================
# Session factory (items 21-30)
# =========================================================================


def test_first_valid_get_session_factory_call_constructs_one_sessionmaker(monkeypatch):
    _install_fake_create_engine(monkeypatch)
    calls = _install_sessionmaker_spy(monkeypatch)
    get_session_factory(_settings())
    assert len(calls) == 1


def test_repeated_same_target_returns_identical_sessionmaker(monkeypatch):
    _install_fake_create_engine(monkeypatch)
    calls = _install_sessionmaker_spy(monkeypatch)
    settings = _settings()
    first = get_session_factory(settings)
    second = get_session_factory(settings)
    assert first is second
    assert len(calls) == 1


def test_repeated_same_target_does_not_construct_another_sessionmaker(monkeypatch):
    _install_fake_create_engine(monkeypatch)
    calls = _install_sessionmaker_spy(monkeypatch)
    settings = _settings()
    get_session_factory(settings)
    get_session_factory(settings)
    get_session_factory(settings)
    assert len(calls) == 1


def test_session_factory_binds_to_the_reused_engine(monkeypatch):
    _install_fake_create_engine(monkeypatch)
    settings = _settings()
    engine = get_engine(settings)
    factory = get_session_factory(settings)
    session = factory()
    try:
        assert session.bind is engine
    finally:
        session.close()


def test_autoflush_remains_false(monkeypatch):
    _install_fake_create_engine(monkeypatch)
    settings = _settings()
    factory = get_session_factory(settings)
    session = factory()
    try:
        assert session.autoflush is False
    finally:
        session.close()


def test_autocommit_remains_false(monkeypatch):
    _install_fake_create_engine(monkeypatch)
    factory = get_session_factory(_settings())
    assert factory.kw.get("autocommit") is False


def test_different_validated_targets_receive_different_factories(monkeypatch):
    _install_fake_create_engine(monkeypatch)
    factory_a = get_session_factory(_settings(database_url=VALID_URL_A))
    factory_b = get_session_factory(_settings(database_url=VALID_URL_B))
    assert factory_a is not factory_b


def test_session_factory_construction_opens_no_connection(monkeypatch):
    calls = _install_fake_create_engine(monkeypatch)
    get_session_factory(_settings())
    engine = calls[0]["engine"]
    engine.connect.assert_not_called()
    engine.raw_connection.assert_not_called()


def test_failed_session_factory_construction_is_not_cached(monkeypatch):
    _install_failing_then_ok_create_engine(monkeypatch, fail_times=1)
    settings = _settings()
    with pytest.raises(RuntimeError):
        get_session_factory(settings)
    assert database._cached_session_factory.cache_info().currsize == 0
    assert database._cached_engine.cache_info().currsize == 0

    factory = get_session_factory(settings)
    assert factory is not None


def test_session_factory_cache_clears_independently_of_engine_cache(monkeypatch):
    _install_fake_create_engine(monkeypatch)
    settings = _settings()
    engine_before = get_engine(settings)
    factory_before = get_session_factory(settings)

    database._cached_session_factory.cache_clear()

    assert database._cached_session_factory.cache_info().currsize == 0
    assert database._cached_engine.cache_info().currsize == 1

    factory_after = get_session_factory(settings)
    assert factory_after is not factory_before
    assert get_engine(settings) is engine_before


# =========================================================================
# Request-scoped Session (items 31-41)
# =========================================================================


def test_two_get_db_invocations_create_different_sessions(monkeypatch):
    _install_fake_create_engine(monkeypatch)
    settings = _settings()

    gen_a = get_db(settings)
    session_a = next(gen_a)
    gen_b = get_db(settings)
    session_b = next(gen_b)

    assert session_a is not session_b

    gen_a.close()
    gen_b.close()


def test_both_sessions_use_the_same_engine(monkeypatch):
    _install_fake_create_engine(monkeypatch)
    settings = _settings()
    engine = get_engine(settings)

    gen_a = get_db(settings)
    session_a = next(gen_a)
    gen_b = get_db(settings)
    session_b = next(gen_b)

    assert session_a.bind is engine
    assert session_b.bind is engine

    gen_a.close()
    gen_b.close()


def test_request_session_closes_after_normal_generator_completion(monkeypatch):
    _install_fake_create_engine(monkeypatch)
    settings = _settings()

    gen = get_db(settings)
    session = next(gen)
    close_calls = []
    monkeypatch.setattr(session, "close", lambda: close_calls.append(True))

    with pytest.raises(StopIteration):
        next(gen)

    assert close_calls == [True]


def test_request_session_closes_after_exception_thrown_into_generator(monkeypatch):
    _install_fake_create_engine(monkeypatch)
    settings = _settings()

    gen = get_db(settings)
    session = next(gen)
    close_calls = []
    monkeypatch.setattr(session, "close", lambda: close_calls.append(True))

    class _SyntheticFailure(Exception):
        pass

    with pytest.raises(_SyntheticFailure):
        gen.throw(_SyntheticFailure("synthetic request failure"))

    assert close_calls == [True]


def test_closing_a_request_session_does_not_dispose_the_engine(monkeypatch):
    _install_fake_create_engine(monkeypatch)
    settings = _settings()
    engine = get_engine(settings)

    gen = get_db(settings)
    next(gen)
    gen.close()

    engine.dispose.assert_not_called()
    assert get_engine(settings) is engine


def test_closing_a_request_session_does_not_invalidate_the_sessionmaker(monkeypatch):
    _install_fake_create_engine(monkeypatch)
    settings = _settings()
    factory = get_session_factory(settings)

    gen = get_db(settings)
    next(gen)
    gen.close()

    assert get_session_factory(settings) is factory


def test_no_automatic_commit_or_rollback_is_introduced(monkeypatch):
    _install_fake_create_engine(monkeypatch)
    settings = _settings()

    gen = get_db(settings)
    session = next(gen)
    commit_calls = []
    rollback_calls = []
    monkeypatch.setattr(session, "commit", lambda: commit_calls.append(True))
    monkeypatch.setattr(session, "rollback", lambda: rollback_calls.append(True))

    gen.close()

    assert commit_calls == []
    assert rollback_calls == []


def test_no_session_level_caching_exists():
    code_only = _code_only_source()
    assert code_only.count("@lru_cache") == 2


# =========================================================================
# Compatibility and scope (items 42-53)
# =========================================================================


def test_assert_firewatch_database_remains_called(monkeypatch):
    _install_fake_create_engine(monkeypatch)
    calls = []
    original = database.assert_firewatch_database

    def _spy(settings=None):
        calls.append(settings)
        return original(settings)

    monkeypatch.setattr(database, "assert_firewatch_database", _spy)

    settings = _settings()
    database.get_engine(settings)
    assert len(calls) == 1

    calls.clear()
    database.get_session_factory(settings)
    assert len(calls) == 1


def test_parse_database_name_behavior_is_unchanged():
    assert parse_database_name(VALID_URL_A) == REQUIRED_DATABASE_NAME


def test_public_function_signatures_remain_compatible():
    engine_sig = inspect.signature(get_engine)
    assert list(engine_sig.parameters) == ["settings"]
    assert engine_sig.parameters["settings"].default is None

    factory_sig = inspect.signature(get_session_factory)
    assert list(factory_sig.parameters) == ["settings"]
    assert factory_sig.parameters["settings"].default is None

    db_sig = inspect.signature(get_db)
    assert list(db_sig.parameters) == ["settings"]


def test_get_db_settings_default_remains_a_fastapi_depends():
    from fastapi.params import Depends as DependsMarker

    db_sig = inspect.signature(get_db)
    default = db_sig.parameters["settings"].default
    assert isinstance(default, DependsMarker)


def test_get_db_is_not_itself_cache_wrapped():
    # FastAPI's dependency_overrides mechanism keys on the exact callable
    # object -- get_db must remain a plain function, never wrapped by a
    # cache decorator of its own.
    assert not hasattr(get_db, "cache_clear")


def test_worker_style_direct_call_to_get_session_factory(monkeypatch):
    _install_fake_create_engine(monkeypatch)
    factory = get_session_factory(_settings())
    session = factory()
    assert session is not None
    session.close()


def test_database_module_contains_exactly_one_create_engine_call():
    code_only = _code_only_source()
    assert code_only.count("create_engine(") == 1


def test_no_module_level_session_construction():
    code_only = _code_only_source()
    assert "Session(" not in code_only
    assert "scoped_session" not in code_only


def test_no_global_engine_or_session_cached_before_first_use():
    assert database._cached_engine.cache_info().currsize == 0
    assert database._cached_session_factory.cache_info().currsize == 0
