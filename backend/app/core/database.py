"""Process-local database Engine/sessionmaker reuse (Phase 6.1B1 --
Process-Local Database Engine and Session Factory Reuse).

Before this phase, get_db() -> get_session_factory() -> get_engine()
built a brand-new SQLAlchemy Engine (and therefore a brand-new
connection pool) on every call -- once per HTTP request, and once per
worker-process startup. This module now caches exactly one Engine and
one sessionmaker per already-validated database target
(DATABASE_URL/DATABASE_NAME pair) for the lifetime of the process, via
two private functools.lru_cache-wrapped helpers keyed only by those two
immutable primitive strings -- never by a Settings object itself (which
is not a stable cache key). assert_firewatch_database() always runs
before either cache is ever consulted, so an unvalidated or unsafe
target is never cached. Every request still gets its own independent
Session -- only the Engine and sessionmaker are shared.
"""

from functools import lru_cache
from typing import Iterator

from fastapi import Depends
from sqlalchemy import create_engine
from sqlalchemy.engine import Engine
from sqlalchemy.engine.url import make_url
from sqlalchemy.exc import ArgumentError
from sqlalchemy.orm import DeclarativeBase, Session, sessionmaker

from app.core.config import Settings, get_settings
from app.core.constants import REQUIRED_DATABASE_NAME

_RESOURCE_CACHE_MAXSIZE = 8


class Base(DeclarativeBase):
    pass


class UnsafeDatabaseTargetError(RuntimeError):
    """Raised when a database target other than firewatch_db is detected."""


def parse_database_name(database_url: str) -> str:
    """Extract the database name portion from a SQLAlchemy database URL.

    Pure string parsing only — never opens a connection. Raises
    UnsafeDatabaseTargetError if the URL is missing, cannot be parsed, or
    does not specify a database name. The raw URL (which may contain a
    password) is never included in any raised message.
    """
    if not database_url:
        raise UnsafeDatabaseTargetError(
            "DATABASE_URL is missing. Refusing to proceed without an "
            f"explicit '{REQUIRED_DATABASE_NAME}' target."
        )

    try:
        parsed_url = make_url(database_url)
    except ArgumentError as exc:
        raise UnsafeDatabaseTargetError(
            "DATABASE_URL is malformed and could not be parsed. Refusing "
            "to proceed."
        ) from exc

    if not parsed_url.database:
        raise UnsafeDatabaseTargetError(
            "DATABASE_URL does not specify a database name. Refusing to "
            "proceed."
        )

    return parsed_url.database


def assert_firewatch_database(settings: Settings | None = None) -> None:
    """Guard against ever targeting a database other than firewatch_db.

    Must be called before any engine, session, or migration is created.
    Performs pure string validation only — never opens a connection.
    Not invoked anywhere in Phase 1 beyond `get_engine` — no database is
    created or connected to yet.
    """
    settings = settings or get_settings()

    if settings.DATABASE_NAME != REQUIRED_DATABASE_NAME:
        raise UnsafeDatabaseTargetError(
            f"DATABASE_NAME is '{settings.DATABASE_NAME}', expected "
            f"'{REQUIRED_DATABASE_NAME}'. Refusing to proceed."
        )

    url_database_name = parse_database_name(settings.DATABASE_URL)

    if url_database_name != settings.DATABASE_NAME:
        raise UnsafeDatabaseTargetError(
            f"DATABASE_URL targets database '{url_database_name}', but "
            f"DATABASE_NAME is '{settings.DATABASE_NAME}'. Both must "
            f"reference '{REQUIRED_DATABASE_NAME}'. Refusing to proceed."
        )


@lru_cache(maxsize=_RESOURCE_CACHE_MAXSIZE)
def _cached_engine(database_url: str, database_name: str) -> Engine:
    """Builds exactly one Engine per (database_url, database_name) pair
    for the lifetime of this process. Only ever called with an already-
    validated target -- get_engine() always runs
    assert_firewatch_database() first, so an unsafe or malformed target
    is never cached here. database_name is not read by this function;
    it is part of the cache key only so a URL/name pair that somehow
    disagrees (impossible after assert_firewatch_database's own equality
    check) can never alias another pair's cached Engine.

    functools.lru_cache never caches a raised exception -- if
    create_engine() itself ever raises, this call is retried (and
    create_engine() invoked again) on the next attempt, never left in a
    half-cached state. Creating an Engine does not open a connection by
    itself (SQLAlchemy engines are lazy) -- no connection is made by
    populating this cache.
    """
    return create_engine(database_url, pool_pre_ping=True)


def get_engine(settings: Settings | None = None) -> Engine:
    """Returns the process-local, cached SQLAlchemy engine for
    firewatch_db, building it lazily on the first call for a given
    validated target and reusing that identical Engine (and its
    connection pool) on every subsequent call with the same target.

    Validates the target database before ever consulting the cache --
    an unvalidated target is never looked up or cached. Different
    validated targets (a different DATABASE_URL or DATABASE_NAME) each
    receive their own Engine; no database is ever created at import
    time -- only on first use, exactly as before this phase.
    """
    settings = settings or get_settings()
    assert_firewatch_database(settings)
    return _cached_engine(settings.DATABASE_URL, settings.DATABASE_NAME)


@lru_cache(maxsize=_RESOURCE_CACHE_MAXSIZE)
def _cached_session_factory(database_url: str, database_name: str) -> sessionmaker:
    """Builds exactly one sessionmaker per (database_url, database_name)
    pair, bound to that same pair's _cached_engine() result -- so a
    sessionmaker for one target always binds to that target's own
    Engine, never another target's. Only ever called with an already-
    validated target, and never caches a raised exception, for the same
    reasons as _cached_engine(). Building a sessionmaker opens no
    connection."""
    engine = _cached_engine(database_url, database_name)
    return sessionmaker(bind=engine, autoflush=False, autocommit=False)


def get_session_factory(settings: Settings | None = None) -> sessionmaker:
    """Returns the process-local, cached sessionmaker for firewatch_db,
    bound to the same reused Engine get_engine() returns for the same
    validated target. Never constructs or caches an actual Session --
    only the sessionmaker factory itself is shared; every caller (each
    HTTP request via get_db(), or a worker process at startup) still
    creates its own independent Session by calling this sessionmaker."""
    settings = settings or get_settings()
    assert_firewatch_database(settings)
    return _cached_session_factory(settings.DATABASE_URL, settings.DATABASE_NAME)


def get_db(settings: Settings = Depends(get_settings)) -> Iterator[Session]:
    """FastAPI dependency yielding one request-scoped Session, closed
    after the request completes regardless of outcome (success, a raised
    HTTPException, or an unhandled error).

    settings defaults to Depends(get_settings) rather than a plain
    `None` default -- FastAPI inspects a dependency callable's own
    parameters when resolving Depends(get_db); a bare `Settings | None
    = None` default (fine for direct, non-FastAPI calls) is otherwise
    misread as a request body/query field of whatever endpoint uses
    this dependency instead of as a nested sub-dependency.
    """
    session_factory = get_session_factory(settings)
    db = session_factory()
    try:
        yield db
    finally:
        db.close()
