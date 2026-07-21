from datetime import datetime

import pytest
from sqlalchemy import JSON, DateTime, Integer, String

from app.core.constants import (
    AUDIT_LOG_ACTION_MAX_LENGTH,
    AUDIT_LOG_HTTP_METHOD_MAX_LENGTH,
    AUDIT_LOG_REQUEST_ID_MAX_LENGTH,
    AUDIT_LOG_RESOURCE_ID_MAX_LENGTH,
    AUDIT_LOG_RESOURCE_TYPE_MAX_LENGTH,
    AUDIT_LOG_RESULT_MAX_LENGTH,
    AUDIT_LOG_SOURCE_IP_MAX_LENGTH,
    AUDIT_LOG_USER_AGENT_MAX_LENGTH,
)
from app.models.audit_log import AuditLog
from app.services.audit_service import (
    MetadataSanitizationError,
    build_audit_context,
    sanitize_metadata,
)

# ---- Model metadata tests: SQLAlchemy metadata inspection only. No
# engine is created and no database connection is made anywhere here.


def test_audit_log_table_name():
    assert AuditLog.__tablename__ == "audit_log"


def test_audit_log_has_documented_columns():
    columns = {c.name for c in AuditLog.__table__.columns}
    assert columns == {
        "audit_log_id",
        "actor_user_id",
        "action",
        "resource_type",
        "resource_id",
        "request_id",
        "http_method",
        "route",
        "result",
        "source_ip",
        "user_agent",
        "metadata_json",
        "created_at",
    }


def test_audit_log_has_no_updated_at_column():
    # Audit rows are immutable -- there is no update timestamp because
    # there is no update path.
    columns = {c.name for c in AuditLog.__table__.columns}
    assert "updated_at" not in columns
    assert "deleted_at" not in columns
    assert "is_deleted" not in columns


def test_audit_log_primary_key():
    pk_columns = [c.name for c in AuditLog.__table__.primary_key.columns]
    assert pk_columns == ["audit_log_id"]
    assert AuditLog.__table__.c.audit_log_id.autoincrement in (True, "auto")


def test_audit_log_actor_user_id_foreign_key_targets_app_user():
    fks = list(AuditLog.__table__.c.actor_user_id.foreign_keys)
    assert len(fks) == 1
    assert fks[0].target_fullname == "app_user.user_id"
    assert fks[0].constraint.name == "fk_audit_log_actor_user_id"


def test_audit_log_actor_user_id_is_nullable():
    assert AuditLog.__table__.c.actor_user_id.nullable is True


def test_audit_log_column_types_lengths_and_nullability():
    table = AuditLog.__table__

    assert isinstance(table.c.action.type, String)
    assert table.c.action.type.length == AUDIT_LOG_ACTION_MAX_LENGTH
    assert table.c.action.nullable is False

    assert isinstance(table.c.resource_type.type, String)
    assert table.c.resource_type.type.length == AUDIT_LOG_RESOURCE_TYPE_MAX_LENGTH
    assert table.c.resource_type.nullable is False

    assert isinstance(table.c.resource_id.type, String)
    assert table.c.resource_id.type.length == AUDIT_LOG_RESOURCE_ID_MAX_LENGTH
    assert table.c.resource_id.nullable is True

    assert isinstance(table.c.request_id.type, String)
    assert table.c.request_id.type.length == AUDIT_LOG_REQUEST_ID_MAX_LENGTH
    assert table.c.request_id.nullable is True
    assert table.c.request_id.index is True

    assert isinstance(table.c.http_method.type, String)
    assert table.c.http_method.type.length == AUDIT_LOG_HTTP_METHOD_MAX_LENGTH
    assert table.c.http_method.nullable is False

    assert isinstance(table.c.route.type, String)
    assert table.c.route.nullable is False

    assert isinstance(table.c.result.type, String)
    assert table.c.result.type.length == AUDIT_LOG_RESULT_MAX_LENGTH
    assert table.c.result.nullable is False

    assert isinstance(table.c.source_ip.type, String)
    assert table.c.source_ip.type.length == AUDIT_LOG_SOURCE_IP_MAX_LENGTH
    assert table.c.source_ip.nullable is True

    assert isinstance(table.c.user_agent.type, String)
    assert table.c.user_agent.type.length == AUDIT_LOG_USER_AGENT_MAX_LENGTH
    assert table.c.user_agent.nullable is True

    assert isinstance(table.c.metadata_json.type, JSON)
    assert table.c.metadata_json.nullable is True

    assert isinstance(table.c.created_at.type, DateTime)
    assert table.c.created_at.nullable is False
    assert table.c.created_at.index is True

    assert isinstance(table.c.audit_log_id.type, Integer)


def test_audit_log_server_default_created_at():
    table = AuditLog.__table__
    assert table.c.created_at.server_default.arg.name == "now"


def test_audit_log_result_check_constraint_allows_exactly_success_and_failure():
    check_constraints = [
        c for c in AuditLog.__table__.constraints if type(c).__name__ == "CheckConstraint"
    ]
    assert len(check_constraints) == 1
    check = check_constraints[0]
    assert check.name == "ck_audit_log_result"
    assert "'success'" in str(check.sqltext)
    assert "'failure'" in str(check.sqltext)


def test_audit_log_has_composite_index_on_resource_type_and_resource_id():
    composite_indexes = [
        idx
        for idx in AuditLog.__table__.indexes
        if {c.name for c in idx.columns} == {"resource_type", "resource_id"}
    ]
    assert len(composite_indexes) == 1
    assert composite_indexes[0].name == "ix_audit_log_resource_type_resource_id"


def test_audit_log_has_no_redundant_unique_index():
    # Nothing on audit_log needs to be unique.
    for idx in AuditLog.__table__.indexes:
        assert idx.unique is False


def test_audit_log_can_be_constructed_in_memory_without_a_database():
    instance = AuditLog(
        audit_log_id=1,
        actor_user_id=1,
        action="auth.login.success",
        resource_type="app_user",
        resource_id="1",
        request_id="abc123",
        http_method="POST",
        route="/api/auth/login",
        result="success",
        source_ip="127.0.0.1",
        user_agent="pytest-fixture-agent",
        metadata_json=None,
        created_at=datetime(2026, 1, 1, 0, 0, 0),
    )

    assert instance.action == "auth.login.success"
    assert instance.actor_user_id == 1


# ---- AuditContext / build_audit_context() (Phase 2.4c) -----------------------


def test_build_audit_context_uses_a_present_valid_request_id():
    context = build_audit_context(
        request_id="abc-123.valid_id",
        http_method="POST",
        route="/api/auth/login",
        source_ip="127.0.0.1",
        user_agent="pytest",
    )

    assert context.request_id == "abc-123.valid_id"


def test_build_audit_context_generates_a_uuid_when_request_id_is_missing():
    context = build_audit_context(
        request_id=None,
        http_method="POST",
        route="/api/auth/login",
        source_ip=None,
        user_agent=None,
    )

    assert len(context.request_id) == 36  # UUID4 string length
    assert context.request_id.count("-") == 4


def test_build_audit_context_rejects_an_overlong_request_id():
    overlong = "a" * (AUDIT_LOG_REQUEST_ID_MAX_LENGTH + 1)

    context = build_audit_context(
        request_id=overlong,
        http_method="POST",
        route="/api/auth/login",
        source_ip=None,
        user_agent=None,
    )

    assert context.request_id != overlong
    assert len(context.request_id) == 36


def test_build_audit_context_rejects_a_malformed_request_id():
    malformed = "not a safe id; drop table audit_log;"

    context = build_audit_context(
        request_id=malformed,
        http_method="POST",
        route="/api/auth/login",
        source_ip=None,
        user_agent=None,
    )

    assert context.request_id != malformed
    assert len(context.request_id) == 36


def test_build_audit_context_truncates_user_agent_and_source_ip_safely():
    context = build_audit_context(
        request_id=None,
        http_method="POST",
        route="/api/auth/login",
        source_ip="x" * 100,
        user_agent="y" * 500,
    )

    assert len(context.source_ip) == AUDIT_LOG_SOURCE_IP_MAX_LENGTH
    assert len(context.user_agent) == AUDIT_LOG_USER_AGENT_MAX_LENGTH


def test_build_audit_context_never_includes_a_query_string():
    context = build_audit_context(
        request_id=None,
        http_method="GET",
        route="/api/auth/me",
        source_ip=None,
        user_agent=None,
    )

    assert "?" not in context.route


# ---- sanitize_metadata() (Phase 2.4c) -----------------------------------------


def test_sanitize_metadata_redacts_a_top_level_sensitive_key():
    result = sanitize_metadata({"password": "hunter2", "username": "officer.somchai"})

    assert result["password"] == "[REDACTED]"
    assert result["username"] == "officer.somchai"


@pytest.mark.parametrize(
    "sensitive_key",
    [
        "password",
        "password_hash",
        "session_token",
        "csrf_token",
        "cookie",
        "Authorization",
        "api_key",
        "apiKey",
        "secret",
        "database_url",
        "connection_string",
        "PASSWORD",
        "Csrf-Token",
    ],
)
def test_sanitize_metadata_redacts_case_insensitively_for_known_markers(sensitive_key):
    result = sanitize_metadata({sensitive_key: "should-not-survive"})

    assert result[sensitive_key] == "[REDACTED]"


def test_sanitize_metadata_redacts_nested_dictionaries():
    original = {"user": {"credentials": {"password": "hunter2"}, "role": "operator"}}

    result = sanitize_metadata(original)

    assert result["user"]["credentials"]["password"] == "[REDACTED]"
    assert result["user"]["role"] == "operator"


def test_sanitize_metadata_handles_lists_of_dicts():
    original = {"attempts": [{"token": "abc"}, {"token": "def"}, "plain-string"]}

    result = sanitize_metadata(original)

    assert result["attempts"][0]["token"] == "[REDACTED]"
    assert result["attempts"][1]["token"] == "[REDACTED]"
    assert result["attempts"][2] == "plain-string"


def test_sanitize_metadata_does_not_mutate_the_original_object():
    original = {"password": "hunter2", "nested": {"api_key": "xyz"}}
    original_copy_for_comparison = {"password": "hunter2", "nested": {"api_key": "xyz"}}

    sanitize_metadata(original)

    assert original == original_copy_for_comparison


def test_sanitize_metadata_allows_small_safe_allowlisted_values():
    result = sanitize_metadata({"required_roles": ["operator", "admin"]})

    assert result == {"required_roles": ["operator", "admin"]}


def test_sanitize_metadata_rejects_excessive_depth():
    deeply_nested: dict = {}
    cursor = deeply_nested
    for _ in range(10):
        cursor["x"] = {}
        cursor = cursor["x"]

    with pytest.raises(MetadataSanitizationError):
        sanitize_metadata(deeply_nested)


def test_sanitize_metadata_rejects_excessive_item_count():
    huge = {str(i): "value" for i in range(1000)}

    with pytest.raises(MetadataSanitizationError):
        sanitize_metadata(huge)


def test_sanitize_metadata_rejects_an_unsupported_value_type():
    with pytest.raises(MetadataSanitizationError):
        sanitize_metadata({"handler": lambda: None})


def test_sanitize_metadata_error_never_includes_the_offending_value():
    class _Marker:
        def __repr__(self) -> str:
            return "S3cretDbPassword!!!"

    with pytest.raises(MetadataSanitizationError) as excinfo:
        sanitize_metadata({"x": _Marker()})

    assert "S3cretDbPassword" not in str(excinfo.value)
