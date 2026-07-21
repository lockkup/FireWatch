from datetime import datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator

from app.core.constants import (
    APP_USER_EMAIL_MAX_LENGTH,
    APP_USER_PASSWORD_MAX_LENGTH,
    APP_USER_PASSWORD_MIN_LENGTH,
    APP_USER_ROLES,
    APP_USER_USERNAME_MAX_LENGTH,
)
from app.core.security import normalize_username


class AppUserCreate(BaseModel):
    """Input for creating a FireWatch login account.

    Not exposed by any API endpoint in Phase 2.4a -- used only by the
    bootstrap-admin script (scripts/create_admin.py) and reserved for
    future Phase 2.4b/2.5 user-management use. `password` is the plain
    password supplied at creation time; it is hashed immediately by the
    service layer and never stored or logged as received.
    """

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    username: str = Field(min_length=1, max_length=APP_USER_USERNAME_MAX_LENGTH)
    email: str | None = Field(default=None, max_length=APP_USER_EMAIL_MAX_LENGTH)
    password: str = Field(
        min_length=APP_USER_PASSWORD_MIN_LENGTH, max_length=APP_USER_PASSWORD_MAX_LENGTH
    )
    role: Literal[APP_USER_ROLES]

    @field_validator("username")
    @classmethod
    def _normalize_username(cls, value: str) -> str:
        return normalize_username(value)


class AppUserResponse(BaseModel):
    """Safe representation of a FireWatch login account.

    Never includes password_hash, failed_login_count, or locked_until --
    those are internal authentication-state fields, not part of any
    general user representation.
    """

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True, from_attributes=True)

    user_id: int
    username: str
    email: str | None = None
    role: Literal[APP_USER_ROLES]
    is_active: bool
    created_at: datetime
    updated_at: datetime
