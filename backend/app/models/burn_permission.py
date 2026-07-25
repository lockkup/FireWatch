from datetime import datetime

from sqlalchemy import (
    CheckConstraint,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    String,
    func,
)
from sqlalchemy.orm import Mapped, mapped_column

from app.core.constants import (
    BURN_PERMISSION_APPROVAL_REFERENCE_MAX_LENGTH,
    BURN_PERMISSION_CONTACT_PHONE_MAX_LENGTH,
    BURN_PERMISSION_RESPONSIBLE_NAME_MAX_LENGTH,
    BURN_PERMISSION_STATUS_MAX_LENGTH,
    BURN_PERMISSION_STATUSES,
    BURN_PERMISSION_TYPE_MAX_LENGTH,
)
from app.core.database import Base


class BurnPermission(Base):
    """A time-bounded administrative authorization to burn (README.md
    section 15 `burn_permission`) -- distinct from PermanentHeatSource's
    standing registration; section 26 rule 8 and section 31 rule 14
    require that a matching permit never permanently excludes or
    silently drops a hotspot.

    zone_id is a required FK to monitoring_zone.zone_id -- unlike
    PermanentHeatSource, this table has no geometry column of its own;
    spatial coverage for a permit is entirely delegated to its
    referenced zone's existing geometry (Phase 2.7A's
    zone_classification_service).

    A permit is CURRENTLY VALID only when permission_status == 'approved'
    AND the evaluated timestamp falls within the inclusive
    [start_datetime, end_datetime] interval. 'future' and 'expired' are
    deliberately never stored permission_status values -- both are
    derived at query time from start_datetime/end_datetime (see
    BurnPermissionRepository.list_valid_for_zone_at()), not persisted
    states. start_datetime/end_datetime are naive UTC, matching
    satellite_hotspot.detected_at_utc's existing convention.

    Overlapping burn_permission records are explicitly allowed (approved
    decision) -- approval_reference is NOT globally unique. No
    is_active column, no geometry column, no daily operating-window
    column, and no issuer/document/evidence column are added in this
    phase. Hard delete is not supported; a permit is deactivated only by
    changing permission_status (e.g. to 'revoked'/'cancelled'), never by
    deleting the row.
    """

    __tablename__ = "burn_permission"
    __table_args__ = (
        CheckConstraint(
            "permission_status IN ({})".format(
                ", ".join(repr(v) for v in BURN_PERMISSION_STATUSES)
            ),
            name="ck_burn_permission_status",
        ),
        CheckConstraint(
            "start_datetime < end_datetime",
            name="ck_burn_permission_datetime_range",
        ),
        Index(
            "ix_burn_permission_zone_status_datetime_lookup",
            "zone_id",
            "permission_status",
            "start_datetime",
            "end_datetime",
        ),
    )

    permission_id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    zone_id: Mapped[int] = mapped_column(
        Integer,
        ForeignKey("monitoring_zone.zone_id", name="fk_burn_permission_zone_id"),
        nullable=False,
    )
    approval_reference: Mapped[str] = mapped_column(
        String(BURN_PERMISSION_APPROVAL_REFERENCE_MAX_LENGTH), nullable=False
    )
    permission_type: Mapped[str] = mapped_column(
        String(BURN_PERMISSION_TYPE_MAX_LENGTH), nullable=False
    )
    start_datetime: Mapped[datetime] = mapped_column(DateTime, nullable=False)
    end_datetime: Mapped[datetime] = mapped_column(DateTime, nullable=False)
    responsible_name: Mapped[str] = mapped_column(
        String(BURN_PERMISSION_RESPONSIBLE_NAME_MAX_LENGTH), nullable=False
    )
    contact_phone: Mapped[str | None] = mapped_column(
        String(BURN_PERMISSION_CONTACT_PHONE_MAX_LENGTH), nullable=True
    )
    permission_status: Mapped[str] = mapped_column(
        String(BURN_PERMISSION_STATUS_MAX_LENGTH), nullable=False, server_default="pending"
    )
    created_at: Mapped[datetime] = mapped_column(DateTime, nullable=False, server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(
        DateTime, nullable=False, server_default=func.now(), onupdate=func.now()
    )
