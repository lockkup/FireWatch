from datetime import datetime

import pytest
from pydantic import ValidationError
from sqlalchemy import Boolean, CheckConstraint, DateTime, Integer, String

from app.core.constants import (
    APP_USER_EMAIL_MAX_LENGTH,
    APP_USER_PASSWORD_HASH_MAX_LENGTH,
    APP_USER_PASSWORD_MAX_LENGTH,
    APP_USER_PASSWORD_MIN_LENGTH,
    APP_USER_ROLE_MAX_LENGTH,
    APP_USER_ROLES,
    APP_USER_USERNAME_MAX_LENGTH,
)
from app.models.user import AppUser
from app.schemas.user import AppUserCreate, AppUserResponse

# ---- Model metadata tests: SQLAlchemy metadata inspection only. No
# engine is created and no database connection is made anywhere here.


def test_app_user_table_name():
    assert AppUser.__tablename__ == "app_user"


def test_app_user_has_documented_columns():
    columns = {c.name for c in AppUser.__table__.columns}
    assert columns == {
        "user_id",
        "username",
        "email",
        "password_hash",
        "role",
        "is_active",
        "failed_login_count",
        "locked_until",
        "password_changed_at",
        "created_at",
        "updated_at",
    }


def test_app_user_primary_key():
    pk_columns = [c.name for c in AppUser.__table__.primary_key.columns]
    assert pk_columns == ["user_id"]
    assert AppUser.__table__.c.user_id.autoincrement in (True, "auto")


def test_app_user_column_types_lengths_and_nullability():
    table = AppUser.__table__

    assert isinstance(table.c.username.type, String)
    assert table.c.username.type.length == APP_USER_USERNAME_MAX_LENGTH
    assert table.c.username.nullable is False
    assert table.c.username.unique is True
    assert table.c.username.index is True

    assert isinstance(table.c.email.type, String)
    assert table.c.email.type.length == APP_USER_EMAIL_MAX_LENGTH
    assert table.c.email.nullable is True
    assert table.c.email.unique is True

    assert isinstance(table.c.password_hash.type, String)
    assert table.c.password_hash.type.length == APP_USER_PASSWORD_HASH_MAX_LENGTH
    assert table.c.password_hash.nullable is False

    assert isinstance(table.c.role.type, String)
    assert table.c.role.type.length == APP_USER_ROLE_MAX_LENGTH
    assert table.c.role.nullable is False

    assert isinstance(table.c.is_active.type, Boolean)
    assert table.c.is_active.nullable is False

    assert isinstance(table.c.failed_login_count.type, Integer)
    assert table.c.failed_login_count.nullable is False

    assert isinstance(table.c.locked_until.type, DateTime)
    assert table.c.locked_until.nullable is True

    assert isinstance(table.c.password_changed_at.type, DateTime)
    assert table.c.password_changed_at.nullable is False

    assert isinstance(table.c.created_at.type, DateTime)
    assert table.c.created_at.nullable is False
    assert isinstance(table.c.updated_at.type, DateTime)
    assert table.c.updated_at.nullable is False


def test_app_user_has_no_soft_delete_column():
    columns = {c.name for c in AppUser.__table__.columns}
    assert "deleted_at" not in columns
    assert "is_deleted" not in columns


def test_app_user_has_no_relationship_or_foreign_key_to_anything():
    # FireWatch-owned identity, completely independent from GUTS ESS --
    # and from every other FireWatch table too, for that matter.
    assert list(AppUser.__table__.foreign_keys) == []


def test_app_user_server_default_values():
    table = AppUser.__table__

    import sqlalchemy as sa

    assert isinstance(table.c.is_active.server_default.arg, sa.True_)
    assert table.c.failed_login_count.server_default.arg == "0"
    assert table.c.password_changed_at.server_default.arg.name == "now"
    assert table.c.created_at.server_default.arg.name == "now"
    assert table.c.updated_at.server_default.arg.name == "now"


def test_app_user_has_role_and_failed_login_count_check_constraints():
    check_constraint_names = {
        constraint.name
        for constraint in AppUser.__table__.constraints
        if isinstance(constraint, CheckConstraint)
    }
    assert "ck_app_user_role" in check_constraint_names
    assert "ck_app_user_failed_login_count_non_negative" in check_constraint_names


def test_app_user_roles_constant_matches_approved_set():
    assert set(APP_USER_ROLES) == {"admin", "operator", "field_officer", "viewer"}


# ---- Schema tests: pure Pydantic validation, no I/O.


def _valid_create_kwargs(**overrides) -> dict:
    defaults = dict(
        username="officer.somchai",
        password="correct-horse-battery-12",
        role="admin",
    )
    defaults.update(overrides)
    return defaults


def test_app_user_create_accepts_valid_input():
    schema = AppUserCreate(**_valid_create_kwargs())

    assert schema.username == "officer.somchai"
    assert schema.role == "admin"
    assert schema.email is None


@pytest.mark.parametrize("role", APP_USER_ROLES)
def test_app_user_create_accepts_every_approved_role(role):
    schema = AppUserCreate(**_valid_create_kwargs(role=role))
    assert schema.role == role


def test_app_user_create_rejects_unknown_role():
    with pytest.raises(ValidationError):
        AppUserCreate(**_valid_create_kwargs(role="superuser"))


def test_app_user_create_normalizes_username():
    schema = AppUserCreate(**_valid_create_kwargs(username="  Officer.Somchai  "))
    assert schema.username == "officer.somchai"


@pytest.mark.parametrize(
    "password", ["short", "x" * (APP_USER_PASSWORD_MIN_LENGTH - 1)]
)
def test_app_user_create_rejects_password_below_minimum_length(password):
    with pytest.raises(ValidationError):
        AppUserCreate(**_valid_create_kwargs(password=password))


def test_app_user_create_rejects_password_above_maximum_length():
    with pytest.raises(ValidationError):
        AppUserCreate(**_valid_create_kwargs(password="x" * (APP_USER_PASSWORD_MAX_LENGTH + 1)))


@pytest.mark.parametrize(
    "length", [APP_USER_PASSWORD_MIN_LENGTH, APP_USER_PASSWORD_MAX_LENGTH]
)
def test_app_user_create_accepts_password_boundary_lengths(length):
    schema = AppUserCreate(**_valid_create_kwargs(password="x" * length))
    assert len(schema.password) == length


def test_app_user_create_rejects_extra_fields():
    with pytest.raises(ValidationError):
        AppUserCreate(**_valid_create_kwargs(unexpected_field="x"))


def test_app_user_create_accepts_optional_email():
    schema = AppUserCreate(**_valid_create_kwargs(email="officer@example.test"))
    assert schema.email == "officer@example.test"


def test_app_user_response_reads_from_orm_instance_and_excludes_password_hash():
    instance = AppUser(
        user_id=1,
        username="officer.somchai",
        email=None,
        password_hash="$argon2id$v=19$m=65536,t=3,p=4$fakefakefakefakefake$fakefakefakefakefakefakefakefake",
        role="admin",
        is_active=True,
        failed_login_count=0,
        locked_until=None,
        password_changed_at=datetime(2026, 1, 1),
        created_at=datetime(2026, 1, 1),
        updated_at=datetime(2026, 1, 1),
    )

    response = AppUserResponse.model_validate(instance)

    assert response.user_id == 1
    assert response.username == "officer.somchai"
    assert not hasattr(response, "password_hash")
    assert "password_hash" not in response.model_dump()
    assert "failed_login_count" not in response.model_dump()
    assert "locked_until" not in response.model_dump()


def test_app_user_response_rejects_extra_fields():
    with pytest.raises(ValidationError):
        AppUserResponse(
            user_id=1,
            username="officer.somchai",
            role="admin",
            is_active=True,
            created_at=datetime(2026, 1, 1),
            updated_at=datetime(2026, 1, 1),
            unexpected_field="x",
        )
