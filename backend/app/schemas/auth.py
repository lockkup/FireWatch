from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

from app.core.constants import APP_USER_ROLES


class LoginRequest(BaseModel):
    """POST /api/auth/login request body.

    password is intentionally not length-validated here against the
    12-128 character creation policy: that policy is enforced at
    account-creation/password-change time, not at every subsequent login
    attempt (a policy change must not retroactively break existing
    passwords). A too-short or too-long password simply fails normal
    Argon2 verification and produces the same generic failure as any
    other wrong password -- it must never receive a different response.
    """

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    username: str = Field(min_length=1)
    password: str = Field(min_length=1)


class CurrentUserResponse(BaseModel):
    """Minimal safe "who am I" view, used by both the login response and
    GET /api/auth/me. Never includes password_hash, failed_login_count,
    locked_until, or any session/CSRF token value."""

    model_config = ConfigDict(extra="forbid", from_attributes=True)

    user_id: int
    username: str
    email: str | None = None
    role: Literal[APP_USER_ROLES]


class LoginResponse(BaseModel):
    """POST /api/auth/login success response body.

    Contains no session token, CSRF token, password, or password_hash --
    both tokens are delivered exclusively via Set-Cookie headers, never
    in the JSON body.
    """

    model_config = ConfigDict(extra="forbid")

    user: CurrentUserResponse
