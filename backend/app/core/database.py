from typing import Iterator

from fastapi import Depends
from sqlalchemy import create_engine
from sqlalchemy.engine import Engine
from sqlalchemy.engine.url import make_url
from sqlalchemy.exc import ArgumentError
from sqlalchemy.orm import DeclarativeBase, Session, sessionmaker

from app.core.config import Settings, get_settings
from app.core.constants import REQUIRED_DATABASE_NAME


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


def get_engine(settings: Settings | None = None) -> Engine:
    """Build a SQLAlchemy engine for firewatch_db.

    Validates the target database before creating the engine. Creating
    an engine does not open a connection by itself (SQLAlchemy engines
    are lazy) — no connection is made anywhere in Phase 1.
    """
    settings = settings or get_settings()
    assert_firewatch_database(settings)
    return create_engine(settings.DATABASE_URL, pool_pre_ping=True)


def get_session_factory(settings: Settings | None = None) -> sessionmaker:
    engine = get_engine(settings)
    return sessionmaker(bind=engine, autoflush=False, autocommit=False)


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
