from datetime import UTC, datetime
from typing import Annotated
from uuid import UUID

from pydantic import (
    AwareDatetime,
    BaseModel,
    ConfigDict,
    StrictBool,
    StringConstraints,
    field_validator,
)

Name = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=150)]
Contact = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=120)]
Specialty = Annotated[str, StringConstraints(strip_whitespace=True, max_length=100)]
Reason = Annotated[str, StringConstraints(strip_whitespace=True, max_length=500)]


class AppointmentCreate(BaseModel):
    # не принимаем поля которых нет в модели
    model_config = ConfigDict(extra="forbid")

    patient_name: Name
    contact: Contact
    specialty: Specialty | None = None
    doctor_name: Annotated[str, StringConstraints(strip_whitespace=True, max_length=150)] | None = None
    requested_at: AwareDatetime | None = None
    reason: Reason | None = None


class ActionBody(BaseModel):
    model_config = ConfigDict(extra="forbid")

    comment: str | None = None
    patient_name: Name | None = None
    contact: Contact | None = None
    specialty: Specialty | None = None
    doctor_name: Annotated[str, StringConstraints(strip_whitespace=True, max_length=150)] | None = None
    requested_at: AwareDatetime | None = None
    reason: Reason | None = None
    slot_available: StrictBool | None = None
    doctor_available: StrictBool | None = None

    # при изменении имени или контакта нельзя передавать пустое значение
    @field_validator("patient_name", "contact")
    @classmethod
    def required_when_present(cls, value: str | None) -> str:
        if value is None:
            raise ValueError("Field must not be null")
        return value


class AppointmentOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    number: str
    status: str
    created_at: datetime
    updated_at: datetime
    patient_name: str
    contact: str
    specialty: str | None
    doctor_name: str | None
    requested_at: datetime | None
    reason: str | None
    slot_available: bool | None
    doctor_available: bool | None

    @field_validator("created_at", "updated_at", "requested_at")
    @classmethod
    def as_utc(cls, value: datetime | None) -> datetime | None:
        # приводим даты к одному часовому поясу
        return value.astimezone(UTC) if value is not None else None


class AppointmentList(BaseModel):
    items: list[AppointmentOut]
    total: int


class ActionsOut(BaseModel):
    actions: list[str]


class HistoryOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    appointment_id: UUID
    action: str
    from_status: str | None
    to_status: str
    actor_role: str
    actor: str
    comment: str | None
    occurred_at: datetime

    @field_validator("occurred_at")
    @classmethod
    def as_utc(cls, value: datetime) -> datetime:
        return value.astimezone(UTC)
