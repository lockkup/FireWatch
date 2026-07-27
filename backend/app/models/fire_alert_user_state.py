from datetime import datetime

from sqlalchemy import DateTime, ForeignKey, Integer, func
from sqlalchemy.orm import Mapped, mapped_column

from app.core.database import Base


class FireAlertUserState(Base):
    """One row per app_user, tracking that user's web-notification "seen"
    cursor for fire_alert (Phase 4B -- Web Alert Polling and Notification
    Center).

    user_id is both the primary key and a foreign key to app_user.user_id
    -- at most one row per user, enforced structurally (a second row for
    the same user is a primary-key violation, never a business-logic
    check). last_seen_alert_id is a monotonic cursor: "seen" means every
    fire_alert row with alert_id <= last_seen_alert_id. It is nullable
    only for a user who has never marked anything seen (every unresolved
    alert then counts as unseen -- see
    app/services/fire_alert_notification_service.py). Moving the cursor
    backward is never done by any code path -- FireAlertUserStateRepository
    has no decrement/reset method, and
    FireAlertNotificationService.mark_seen_through() only ever advances it
    (via an atomic conditional UPDATE, never a plain overwrite).

    No FK here has an explicit ondelete -- deleting an app_user or
    fire_alert row is not a capability this application has anywhere, and
    this table must never silently cascade-delete real alert history or
    a real user account if that ever changed. No alert-delivery
    destination, personal contact field, raw message, exception, token,
    cookie, or credential is ever stored in any column here.
    """

    __tablename__ = "fire_alert_user_state"

    user_id: Mapped[int] = mapped_column(
        Integer,
        ForeignKey("app_user.user_id", name="fk_fire_alert_user_state_user_id"),
        primary_key=True,
    )
    last_seen_alert_id: Mapped[int | None] = mapped_column(
        Integer,
        ForeignKey("fire_alert.alert_id", name="fk_fire_alert_user_state_last_seen_alert_id"),
        nullable=True,
    )
    last_seen_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, nullable=False, server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(
        DateTime, nullable=False, server_default=func.now(), onupdate=func.now()
    )
