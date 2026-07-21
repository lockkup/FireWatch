from datetime import datetime

from sqlalchemy import Boolean, CheckConstraint, DateTime, Integer, String, func, true
from sqlalchemy.orm import Mapped, mapped_column

from app.core.constants import (
    APP_USER_EMAIL_MAX_LENGTH,
    APP_USER_PASSWORD_HASH_MAX_LENGTH,
    APP_USER_ROLE_MAX_LENGTH,
    APP_USER_ROLES,
    APP_USER_USERNAME_MAX_LENGTH,
)
from app.core.database import Base


class AppUser(Base):
    """A FireWatch-owned login account (Phase 2.4a — Authentication
    Foundation).

    Deliberately named `app_user`, not `user`, to avoid any ambiguity with
    MySQL's own `mysql.user` system table. Completely independent from
    GUTS ESS -- no relationship, foreign key, or shared identifier of any
    kind connects this table to any GUTS ESS system.

    `role` is stored and validated here only; general role-based endpoint
    authorization is Phase 2.4b's responsibility, not this model's.
    Deactivation uses `is_active` (matching the existing `area_type`/
    `monitoring_area` idiom) -- no soft-delete timestamp is added.
    """

    __tablename__ = "app_user"
    __table_args__ = (
        CheckConstraint(
            "role IN ({})".format(", ".join(repr(v) for v in APP_USER_ROLES)),
            name="ck_app_user_role",
        ),
        CheckConstraint(
            "failed_login_count >= 0",
            name="ck_app_user_failed_login_count_non_negative",
        ),
    )

    user_id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    username: Mapped[str] = mapped_column(
        String(APP_USER_USERNAME_MAX_LENGTH), nullable=False, unique=True, index=True
    )
    # Reserved for future use only (e.g. a future self-service password
    # reset flow) -- not the login identifier and not read anywhere in
    # Phase 2.4a.
    email: Mapped[str | None] = mapped_column(
        String(APP_USER_EMAIL_MAX_LENGTH), nullable=True, unique=True
    )
    password_hash: Mapped[str] = mapped_column(
        String(APP_USER_PASSWORD_HASH_MAX_LENGTH), nullable=False
    )
    role: Mapped[str] = mapped_column(String(APP_USER_ROLE_MAX_LENGTH), nullable=False)
    is_active: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=true())
    failed_login_count: Mapped[int] = mapped_column(Integer, nullable=False, server_default="0")
    locked_until: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    password_changed_at: Mapped[datetime] = mapped_column(
        DateTime, nullable=False, server_default=func.now()
    )
    created_at: Mapped[datetime] = mapped_column(DateTime, nullable=False, server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(
        DateTime, nullable=False, server_default=func.now(), onupdate=func.now()
    )
