from sqlalchemy import DateTime, Integer

from app.models.fire_alert_user_state import FireAlertUserState


def test_table_name():
    assert FireAlertUserState.__tablename__ == "fire_alert_user_state"


def test_has_documented_columns():
    columns = {c.name for c in FireAlertUserState.__table__.columns}
    assert columns == {"user_id", "last_seen_alert_id", "last_seen_at", "created_at", "updated_at"}


def test_primary_key_is_user_id():
    pk_columns = [c.name for c in FireAlertUserState.__table__.primary_key.columns]
    assert pk_columns == ["user_id"]


def test_last_seen_alert_id_and_last_seen_at_are_nullable():
    table = FireAlertUserState.__table__
    assert table.c.last_seen_alert_id.nullable is True
    assert table.c.last_seen_at.nullable is True


def test_created_at_and_updated_at_are_not_nullable_with_defaults():
    table = FireAlertUserState.__table__
    for name in ("created_at", "updated_at"):
        column = table.c[name]
        assert isinstance(column.type, DateTime)
        assert column.nullable is False
        assert column.server_default is not None


def test_last_seen_alert_id_is_integer():
    assert isinstance(FireAlertUserState.__table__.c.last_seen_alert_id.type, Integer)


def test_foreign_key_targets():
    table = FireAlertUserState.__table__
    fk_by_column = {fk.parent.name: fk for fk in table.foreign_keys}
    assert fk_by_column["user_id"].target_fullname == "app_user.user_id"
    assert fk_by_column["last_seen_alert_id"].target_fullname == "fire_alert.alert_id"


def test_exactly_two_foreign_keys():
    assert len(FireAlertUserState.__table__.foreign_keys) == 2


def test_no_foreign_key_has_explicit_ondelete():
    for fk in FireAlertUserState.__table__.foreign_keys:
        assert fk.ondelete is None


def test_declares_no_relationship_mapping():
    from sqlalchemy import inspect as sa_inspect

    mapper = sa_inspect(FireAlertUserState)
    assert list(mapper.relationships) == []


def test_no_forbidden_columns_present():
    columns = {c.name for c in FireAlertUserState.__table__.columns}
    forbidden_substrings = (
        "message",
        "body",
        "phone",
        "email",
        "url",
        "password",
        "secret",
        "token",
        "webhook",
        "destination",
        "exception",
        "traceback",
        "cookie",
    )
    for column_name in columns:
        for forbidden in forbidden_substrings:
            assert forbidden not in column_name.lower()


def test_model_class_has_no_delete_reset_or_decrement_method():
    public_attrs = {
        name
        for name in dir(FireAlertUserState)
        if not name.startswith("_") and name not in FireAlertUserState.__table__.columns
    }
    forbidden = {"delete", "reset", "decrement", "remove"}
    assert not (public_attrs & forbidden)
