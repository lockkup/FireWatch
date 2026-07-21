from datetime import datetime

from sqlalchemy import DateTime, ForeignKey, Integer, String, func
from sqlalchemy.orm import Mapped, mapped_column

from app.core.constants import (
    SESSION_TOKEN_HASH_LENGTH,
    USER_SESSION_IP_ADDRESS_MAX_LENGTH,
    USER_SESSION_USER_AGENT_MAX_LENGTH,
)
from app.core.database import Base


class UserSession(Base):
    """One server-side, revocable login session for an `app_user`
    (Phase 2.4a — Authentication Foundation).

    Only SHA-256 hashes of the raw session token and raw CSRF token are
    ever stored -- the raw values exist only transiently in memory and in
    the client's HttpOnly cookies, never in the database, a log line, or
    an exception message. A session/CSRF token is already a
    cryptographically random, high-entropy value (unlike a human
    password), so a fast hash is appropriate here; slow password hashing
    would be unnecessary for this purpose.

    Absolute expiration only -- `expires_at` is fixed at creation
    (Settings.AUTH_SESSION_HOURS) and is never extended by
    `last_seen_at` updates or any other activity (no sliding expiration).
    """

    __tablename__ = "user_session"

    session_id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    user_id: Mapped[int] = mapped_column(
        Integer,
        ForeignKey("app_user.user_id", name="fk_user_session_user_id"),
        nullable=False,
        index=True,
    )
    session_token_hash: Mapped[str] = mapped_column(
        String(SESSION_TOKEN_HASH_LENGTH), nullable=False, unique=True, index=True
    )
    csrf_token_hash: Mapped[str] = mapped_column(
        String(SESSION_TOKEN_HASH_LENGTH), nullable=False
    )
    created_at: Mapped[datetime] = mapped_column(DateTime, nullable=False, server_default=func.now())
    expires_at: Mapped[datetime] = mapped_column(DateTime, nullable=False, index=True)
    last_seen_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    revoked_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    user_agent: Mapped[str | None] = mapped_column(
        String(USER_SESSION_USER_AGENT_MAX_LENGTH), nullable=True
    )
    ip_address: Mapped[str | None] = mapped_column(
        String(USER_SESSION_IP_ADDRESS_MAX_LENGTH), nullable=True
    )
