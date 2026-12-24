from datetime import datetime
from uuid import UUID, uuid4

from sqlalchemy import Boolean, CheckConstraint, DateTime, ForeignKey, Integer, String, Text
from sqlalchemy import Uuid, func
from sqlalchemy.orm import Mapped, mapped_column

from app.constants import STATUSES
from app.db import Base

status_values = ", ".join(f"'{status}'" for status in STATUSES)


class Appointment(Base):
    __tablename__ = "appointments"
    __table_args__ = (
        CheckConstraint(f"status IN ({status_values})", name="ck_appointments_status"),
    )

    id: Mapped[UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True, default=uuid4)
    # номер записи должен быть уникальным
    number: Mapped[str] = mapped_column(String(15), nullable=False, unique=True)
    status: Mapped[str] = mapped_column(String(32), nullable=False, index=True, default="new")
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now(), onupdate=func.now()
    )

    patient_name: Mapped[str] = mapped_column(String(150), nullable=False)
    contact: Mapped[str] = mapped_column(String(120), nullable=False)
    specialty: Mapped[str | None] = mapped_column(String(100), nullable=True)
    doctor_name: Mapped[str | None] = mapped_column(String(150), nullable=True)
    requested_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    reason: Mapped[str | None] = mapped_column(String(500), nullable=True)
    # none - еще не проверено, true - да, false - нет
    slot_available: Mapped[bool | None] = mapped_column(Boolean, nullable=True)
    doctor_available: Mapped[bool | None] = mapped_column(Boolean, nullable=True)


class History(Base):
    __tablename__ = "appointment_history"
    __table_args__ = (
        CheckConstraint(
            f"from_status IS NULL OR from_status IN ({status_values})",
            name="ck_history_from_status",
        ),
        CheckConstraint(f"to_status IN ({status_values})", name="ck_history_to_status"),
    )

    # история хранит каждое действие по записи
    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    appointment_id: Mapped[UUID] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("appointments.id", ondelete="RESTRICT"),
        nullable=False,
        index=True,
    )
    action: Mapped[str] = mapped_column(String(64), nullable=False)
    from_status: Mapped[str | None] = mapped_column(String(32), nullable=True)
    to_status: Mapped[str] = mapped_column(String(32), nullable=False)
    actor_role: Mapped[str] = mapped_column(String(32), nullable=False)
    actor: Mapped[str] = mapped_column(String(150), nullable=False)
    comment: Mapped[str | None] = mapped_column(Text, nullable=True)
    occurred_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
