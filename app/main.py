from datetime import UTC, datetime
from http import HTTPStatus
from typing import Annotated
from uuid import UUID, uuid4

from fastapi import Depends, FastAPI, Header, Query, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from pydantic import AwareDatetime
from sqlalchemy import func, select, text
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session
from starlette.exceptions import HTTPException

from app.constants import ROLES, STATUSES
from app.db import get_db
from app.errors import ApiError
from app.models import Appointment, History
from app.schemas import (
    ActionBody,
    ActionsOut,
    AppointmentCreate,
    AppointmentList,
    AppointmentOut,
    HistoryOut,
)
from app.states import get_state

app = FastAPI(title="Запись к врачу")
PREFIX = "/api/v1/appointments"

DbSession = Annotated[Session, Depends(get_db)]
RoleHeader = Annotated[str, Header(alias="X-Role")]
ActorHeader = Annotated[str, Header(alias="X-Actor", min_length=1, max_length=150)]


def error_response(status_code: int, error: str, detail: str) -> JSONResponse:
    return JSONResponse(status_code=status_code, content={"error": error, "detail": detail})


@app.exception_handler(ApiError)
def handle_api_error(request: Request, exc: ApiError) -> JSONResponse:
    return error_response(exc.status_code, exc.error, exc.detail)


@app.exception_handler(RequestValidationError)
def handle_validation_error(request: Request, exc: RequestValidationError) -> JSONResponse:
    detail = "; ".join(
        f"{'.'.join(map(str, err['loc']))}: {err['msg']}"
        for err in exc.errors()
    )
    return error_response(422, "validation_error", detail)


@app.exception_handler(HTTPException)
def handle_http_error(request: Request, exc: HTTPException) -> JSONResponse:
    try:
        error = HTTPStatus(exc.status_code).name.lower()
    except ValueError:
        error = "http_error"
    return JSONResponse(
        status_code=exc.status_code,
        content={"error": error, "detail": str(exc.detail)},
        headers=exc.headers,
    )


@app.exception_handler(SQLAlchemyError)
def handle_db_error(request: Request, exc: SQLAlchemyError) -> JSONResponse:
    return error_response(500, "internal_error", "Ошибка базы данных")


@app.exception_handler(Exception)
def handle_unexpected_error(request: Request, exc: Exception) -> JSONResponse:
    return error_response(500, "internal_error", "Внутренняя ошибка сервера")


def validate_role(role: str) -> None:
    if role not in ROLES:
        raise ApiError(403, "forbidden", "Неизвестная роль")


def validate_actor(actor: str) -> str:
    actor = actor.strip()
    if not actor:
        raise ApiError(422, "validation_error", "Укажите исполнителя")
    return actor


def find_appointment(db: Session, appointment_id: UUID, *, lock: bool = False) -> Appointment:
    statement = select(Appointment).where(Appointment.id == appointment_id)
    if lock:
        # блокируем запись пока идет изменение
        statement = statement.with_for_update()
    appointment = db.scalar(statement)
    if appointment is None:
        raise ApiError(404, "not_found", "Запись не найдена")
    return appointment


@app.post(PREFIX, response_model=AppointmentOut, status_code=201)
def create_appointment(
    body: AppointmentCreate,
    db: DbSession,
    role: RoleHeader,
    actor: ActorHeader,
) -> AppointmentOut:
    validate_role(role)
    if role != "patient":
        raise ApiError(403, "forbidden", "Создать запись может только пациент")
    actor = validate_actor(actor)
    # создаем запись и историю в одной транзакции
    with db.begin():
        appointment_id = uuid4()
        now = datetime.now(UTC)
        appointment = Appointment(
            id=appointment_id,
            number=f"AP-{appointment_id.hex[:12].upper()}",
            status="new",
            created_at=now,
            updated_at=now,
            **body.model_dump(),
        )
        db.add(appointment)
        db.flush()
        db.add(History(
            appointment_id=appointment.id,
            action="create",
            from_status=None,
            to_status=appointment.status,
            actor_role=role,
            actor=actor,
            comment=None,
            occurred_at=now,
        ))
        db.flush()
        result = AppointmentOut.model_validate(appointment)
    return result


@app.get(PREFIX, response_model=AppointmentList)
def list_appointments(
    db: DbSession,
    status: Annotated[list[str] | None, Query()] = None,
    created_from: AwareDatetime | None = None,
    created_to: AwareDatetime | None = None,
    specialty: str | None = None,
    limit: Annotated[int, Query(ge=1, le=100)] = 20,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> AppointmentList:
    # собираем фильтры которые передал пользователь
    conditions = []
    if status:
        if any(value not in STATUSES for value in status):
            raise ApiError(422, "validation_error", "Неизвестный статус")
        conditions.append(Appointment.status.in_(status))
    if created_from is not None:
        conditions.append(Appointment.created_at >= created_from)
    if created_to is not None:
        conditions.append(Appointment.created_at <= created_to)
    if created_from is not None and created_to is not None and created_from > created_to:
        raise ApiError(422, "validation_error", "created_from позже created_to")
    if specialty is not None:
        conditions.append(Appointment.specialty == specialty)
    total = db.scalar(select(func.count()).select_from(Appointment).where(*conditions))
    items = db.scalars(
        select(Appointment).where(*conditions)
        .order_by(Appointment.created_at.desc(), Appointment.id)
        .limit(limit).offset(offset)
    ).all()
    return AppointmentList(items=[AppointmentOut.model_validate(item) for item in items], total=total)


@app.get(PREFIX + "/{id}", response_model=AppointmentOut)
def get_appointment(id: UUID, db: DbSession) -> AppointmentOut:
    return AppointmentOut.model_validate(find_appointment(db, id))


@app.get(PREFIX + "/{id}/actions", response_model=ActionsOut)
def available_actions(id: UUID, db: DbSession, role: RoleHeader) -> ActionsOut:
    validate_role(role)
    appointment = find_appointment(db, id)
    return ActionsOut(actions=get_state(appointment.status).available_actions(role))


@app.post(PREFIX + "/{id}/actions/{action}", response_model=AppointmentOut)
def perform_action(
    id: UUID,
    action: str,
    body: ActionBody,
    db: DbSession,
    role: RoleHeader,
    actor: ActorHeader,
) -> AppointmentOut:
    validate_role(role)
    actor = validate_actor(actor)
    # берем только переданные поля, комментарий записываем отдельно
    fields = body.model_dump(exclude_unset=True, exclude={"comment"})
    with db.begin():
        appointment = find_appointment(db, id, lock=True)
        from_status = appointment.status
        # вызываем действие для текущего состояния
        get_state(from_status).apply(appointment, action, role, fields)
        now = datetime.now(UTC)
        appointment.updated_at = now
        db.add(History(
            appointment_id=appointment.id,
            action=action,
            from_status=from_status,
            to_status=appointment.status,
            actor_role=role,
            actor=actor,
            comment=body.comment,
            occurred_at=now,
        ))
        db.flush()
        result = AppointmentOut.model_validate(appointment)
    return result


@app.get(PREFIX + "/{id}/history", response_model=list[HistoryOut])
def get_history(id: UUID, db: DbSession) -> list[HistoryOut]:
    find_appointment(db, id)
    records = db.scalars(
        select(History).where(History.appointment_id == id)
        .order_by(History.occurred_at, History.id)
    ).all()
    return [HistoryOut.model_validate(record) for record in records]


@app.get("/health")
def health(db: DbSession) -> dict[str, str]:
    try:
        db.execute(text("SELECT 1"))
    except SQLAlchemyError as exc:
        raise ApiError(503, "db_unavailable", "База данных недоступна") from exc
    return {"status": "ok", "db": "ok"}
