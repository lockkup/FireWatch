from datetime import datetime

from sqlalchemy import DateTime, Integer, String

from app.core.constants import (
    SESSION_TOKEN_HASH_LENGTH,
    USER_SESSION_IP_ADDRESS_MAX_LENGTH,
    USER_SESSION_USER_AGENT_MAX_LENGTH,
)
from app.models.user_session import UserSession

# ---- Model metadata tests: SQLAlchemy metadata inspection only. No
# engine is created and no database connection is made anywhere here.


def test_user_session_table_name():
    assert UserSession.__tablename__ == "user_session"


def test_user_session_has_documented_columns():
    columns = {c.name for c in UserSession.__table__.columns}
    assert columns == {
        "session_id",
        "user_id",
        "session_token_hash",
        "csrf_token_hash",
        "created_at",
        "expires_at",
        "last_seen_at",
        "revoked_at",
        "user_agent",
        "ip_address",
    }


def test_user_session_primary_key():
    pk_columns = [c.name for c in UserSession.__table__.primary_key.columns]
    assert pk_columns == ["session_id"]
    assert UserSession.__table__.c.session_id.autoincrement in (True, "auto")


def test_user_session_foreign_key_targets_app_user():
    fks = list(UserSession.__table__.c.user_id.foreign_keys)
    assert len(fks) == 1
    assert fks[0].target_fullname == "app_user.user_id"
    assert fks[0].constraint.name == "fk_user_session_user_id"


def test_user_session_column_types_lengths_and_nullability():
    table = UserSession.__table__

    assert isinstance(table.c.user_id.type, Integer)
    assert table.c.user_id.nullable is False
    assert table.c.user_id.index is True

    assert isinstance(table.c.session_token_hash.type, String)
    assert table.c.session_token_hash.type.length == SESSION_TOKEN_HASH_LENGTH
    assert table.c.session_token_hash.nullable is False
    assert table.c.session_token_hash.unique is True
    assert table.c.session_token_hash.index is True

    assert isinstance(table.c.csrf_token_hash.type, String)
    assert table.c.csrf_token_hash.type.length == SESSION_TOKEN_HASH_LENGTH
    assert table.c.csrf_token_hash.nullable is False

    assert isinstance(table.c.created_at.type, DateTime)
    assert table.c.created_at.nullable is False

    assert isinstance(table.c.expires_at.type, DateTime)
    assert table.c.expires_at.nullable is False
    assert table.c.expires_at.index is True

    assert isinstance(table.c.last_seen_at.type, DateTime)
    assert table.c.last_seen_at.nullable is True

    assert isinstance(table.c.revoked_at.type, DateTime)
    assert table.c.revoked_at.nullable is True

    assert isinstance(table.c.user_agent.type, String)
    assert table.c.user_agent.type.length == USER_SESSION_USER_AGENT_MAX_LENGTH
    assert table.c.user_agent.nullable is True

    assert isinstance(table.c.ip_address.type, String)
    assert table.c.ip_address.type.length == USER_SESSION_IP_ADDRESS_MAX_LENGTH
    assert table.c.ip_address.nullable is True


def test_user_session_server_default_created_at():
    table = UserSession.__table__
    assert table.c.created_at.server_default.arg.name == "now"


def test_user_session_has_no_check_constraints():
    # Deliberately none -- no enum-like or non-negative-integer field
    # exists on this table.
    check_constraints = [c for c in UserSession.__table__.constraints if type(c).__name__ == "CheckConstraint"]
    assert check_constraints == []


def test_user_session_can_be_constructed_in_memory_without_a_database():
    # No session, no engine, no database connection anywhere in this test.
    instance = UserSession(
        session_id=1,
        user_id=1,
        session_token_hash="a" * 64,
        csrf_token_hash="b" * 64,
        created_at=datetime(2026, 1, 1, 0, 0, 0),
        expires_at=datetime(2026, 1, 1, 12, 0, 0),
        last_seen_at=None,
        revoked_at=None,
        user_agent="pytest-fixture-agent",
        ip_address="127.0.0.1",
    )

    assert instance.session_token_hash == "a" * 64
    assert instance.revoked_at is None
