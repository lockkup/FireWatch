from datetime import datetime

import pytest
from pydantic import ValidationError
from sqlalchemy import Boolean, DateTime, Integer, String, Text

from app.core.constants import (
    AREA_TYPE_CODE_MAX_LENGTH,
    AREA_TYPE_NAME_MAX_LENGTH,
    RISK_SCORE_MAX,
    RISK_SCORE_MIN,
)
from app.models.area_type import AreaType
from app.schemas.area_type import AreaTypeCreate, AreaTypeResponse, AreaTypeUpdate

# ---- Model metadata tests: SQLAlchemy metadata inspection only.
# No engine is created and no database connection is made anywhere here.


def test_area_type_table_name():
    assert AreaType.__tablename__ == "area_type"


def test_area_type_has_documented_columns():
    columns = {c.name for c in AreaType.__table__.columns}
    assert columns == {
        "area_type_id",
        "type_code",
        "type_name",
        "description",
        "map_color",
        "default_risk_score",
        "default_alert_action",
        "is_active",
        "created_at",
        "updated_at",
    }


def test_area_type_primary_key():
    pk_columns = [c.name for c in AreaType.__table__.primary_key.columns]
    assert pk_columns == ["area_type_id"]
    assert AreaType.__table__.c.area_type_id.autoincrement in (True, "auto")


def test_area_type_column_types_and_constraints():
    table = AreaType.__table__

    assert isinstance(table.c.type_code.type, String)
    assert table.c.type_code.type.length == AREA_TYPE_CODE_MAX_LENGTH
    assert table.c.type_code.nullable is False
    assert table.c.type_code.unique is True

    assert isinstance(table.c.type_name.type, String)
    assert table.c.type_name.type.length == AREA_TYPE_NAME_MAX_LENGTH
    assert table.c.type_name.nullable is False

    assert isinstance(table.c.description.type, Text)
    assert table.c.description.nullable is True

    assert isinstance(table.c.default_risk_score.type, Integer)
    assert table.c.default_risk_score.nullable is False

    assert isinstance(table.c.is_active.type, Boolean)
    assert table.c.is_active.nullable is False

    assert isinstance(table.c.created_at.type, DateTime)
    assert table.c.created_at.nullable is False
    assert isinstance(table.c.updated_at.type, DateTime)
    assert table.c.updated_at.nullable is False


def test_area_type_has_no_foreign_keys():
    # No foreign key is documented for area_type at this phase (README.md section 15).
    assert list(AreaType.__table__.foreign_keys) == []


# ---- Schema tests: pure Pydantic validation, no I/O.


def test_area_type_create_valid_input():
    schema = AreaTypeCreate(type_code="forest", type_name="Forest area", default_risk_score=70)

    assert schema.type_code == "forest"
    assert schema.default_risk_score == 70
    assert schema.is_active is True


def test_area_type_create_rejects_extra_fields():
    with pytest.raises(ValidationError):
        AreaTypeCreate(type_code="forest", type_name="Forest area", unexpected_field="x")


def test_area_type_create_rejects_risk_score_above_max():
    with pytest.raises(ValidationError):
        AreaTypeCreate(type_code="forest", type_name="Forest area", default_risk_score=RISK_SCORE_MAX + 1)


def test_area_type_create_rejects_risk_score_below_min():
    with pytest.raises(ValidationError):
        AreaTypeCreate(type_code="forest", type_name="Forest area", default_risk_score=RISK_SCORE_MIN - 1)


def test_area_type_create_rejects_type_code_too_long():
    with pytest.raises(ValidationError):
        AreaTypeCreate(type_code="x" * (AREA_TYPE_CODE_MAX_LENGTH + 1), type_name="Forest area")


def test_area_type_create_rejects_empty_type_code():
    with pytest.raises(ValidationError):
        AreaTypeCreate(type_code="", type_name="Forest area")


def test_area_type_create_strips_whitespace():
    schema = AreaTypeCreate(type_code="  forest  ", type_name="  Forest area  ")

    assert schema.type_code == "forest"
    assert schema.type_name == "Forest area"


def test_area_type_update_rejects_empty_request():
    with pytest.raises(ValidationError):
        AreaTypeUpdate()


def test_area_type_update_accepts_single_field():
    schema = AreaTypeUpdate(default_risk_score=90)

    assert schema.default_risk_score == 90
    assert schema.model_fields_set == {"default_risk_score"}


def test_area_type_update_rejects_extra_fields():
    with pytest.raises(ValidationError):
        AreaTypeUpdate(unexpected_field="x")


def test_area_type_response_reads_from_orm_instance():
    # Constructs a plain in-memory model instance -- no session, no engine,
    # no database connection.
    instance = AreaType(
        area_type_id=1,
        type_code="forest",
        type_name="Forest area",
        description=None,
        map_color="#2D8A57",
        default_risk_score=70,
        default_alert_action=None,
        is_active=True,
        created_at=datetime(2026, 1, 1),
        updated_at=datetime(2026, 1, 1),
    )

    response = AreaTypeResponse.model_validate(instance)

    assert response.area_type_id == 1
    assert response.type_code == "forest"
    assert response.default_risk_score == 70
