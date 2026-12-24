from app.constants import DETAIL_FIELDS
from app.errors import ApiError


def _no_fields(fields: dict) -> None:
    if fields:
        raise ApiError(422, "invalid_fields", "Для этого действия нельзя передавать поля записи.")


def _reset_results(appointment) -> None:
    appointment.slot_available = None
    appointment.doctor_available = None


def _data_complete(appointment) -> bool:
    for field in DETAIL_FIELDS:
        value = getattr(appointment, field)
        if value is None or (isinstance(value, str) and not value.strip()):
            return False
    return True


class State:
    # общие проверки для всех состояний
    actions: dict[str, str] = {}

    def available_actions(self, role: str) -> list[str]:
        return [action for action, allowed_role in self.actions.items() if allowed_role == role]

    def apply(self, appointment, action: str, role: str, fields: dict) -> None:
        if action not in self.actions:
            raise ApiError(409, "invalid_action", "Действие недопустимо в текущем состоянии.")
        if self.actions[action] != role:
            raise ApiError(403, "forbidden", "Роль не имеет права на это действие.")
        if action == "cancel":
            self._cancel(appointment, fields)
        else:
            self._perform(appointment, action, fields)

    def _perform(self, appointment, action: str, fields: dict) -> None:
        raise ApiError(409, "invalid_action", "Действие недопустимо в текущем состоянии.")

    def _cancel(self, appointment, fields: dict) -> None:
        _no_fields(fields)
        appointment.status = "cancelled"


class NewState(State):
    actions = {"check_data": "registry", "cancel": "patient"}

    def _perform(self, appointment, action: str, fields: dict) -> None:
        _no_fields(fields)
        if _data_complete(appointment):
            _reset_results(appointment)
            appointment.status = "under_review"
        else:
            appointment.status = "awaiting_clarification"


class AwaitingClarificationState(State):
    actions = {"resubmit": "patient", "expire": "system", "cancel": "patient"}

    def _perform(self, appointment, action: str, fields: dict) -> None:
        if action == "resubmit":
            self._resubmit(appointment, fields)
        else:
            self._expire(appointment, fields)

    def _resubmit(self, appointment, fields: dict) -> None:
        if not fields or not fields.keys() <= set(DETAIL_FIELDS):
            raise ApiError(422, "invalid_fields", "Передайте хотя бы один изменяемый реквизит записи.")
        for field in ("patient_name", "contact"):
            if field in fields and fields[field] is None:
                raise ApiError(422, "invalid_fields", "ФИО пациента и контакт не могут быть пустыми.")
        for field, value in fields.items():
            setattr(appointment, field, value)
        _reset_results(appointment)
        appointment.status = "new"

    def _expire(self, appointment, fields: dict) -> None:
        # закрываем запись если система передала действие expire
        _no_fields(fields)
        appointment.status = "expired"


class UnderReviewState(State):
    actions = {"check_slot": "registry", "check_doctor": "doctor", "cancel": "patient"}

    def _perform(self, appointment, action: str, fields: dict) -> None:
        if action == "check_slot":
            self._record_result(appointment, fields, "slot_available")
        else:
            self._record_result(appointment, fields, "doctor_available")

    def _record_result(self, appointment, fields: dict, field: str) -> None:
        if fields.keys() != {field} or type(fields[field]) is not bool:
            raise ApiError(422, "invalid_fields", f"Требуется одно логическое поле {field}.")
        if getattr(appointment, field) is not None:
            raise ApiError(422, "condition_not_met", "Эта проверка уже выполнена.")
        setattr(appointment, field, fields[field])
        # меняем статус только после двух проверок
        if appointment.slot_available is not None and appointment.doctor_available is not None:
            appointment.status = "reviewed"


class ReviewedState(State):
    actions = {"confirm": "system", "reject": "system", "cancel": "patient"}

    def _perform(self, appointment, action: str, fields: dict) -> None:
        if action == "confirm":
            self._confirm(appointment, fields)
        else:
            self._reject(appointment, fields)

    def _confirm(self, appointment, fields: dict) -> None:
        _no_fields(fields)
        if appointment.slot_available is not True or appointment.doctor_available is not True:
            raise ApiError(422, "condition_not_met", "Для подтверждения обе проверки должны быть положительными.")
        appointment.status = "confirmed"

    def _reject(self, appointment, fields: dict) -> None:
        _no_fields(fields)
        slot = appointment.slot_available
        doctor = appointment.doctor_available
        if slot is None or doctor is None or (slot is not False and doctor is not False):
            raise ApiError(422, "condition_not_met", "Для отказа нужны обе завершённые проверки, хотя бы одна отрицательная.")
        appointment.status = "rejected"


# конечные состояния, действий больше нет
class ConfirmedState(State):
    pass


class RejectedState(State):
    pass


class ExpiredState(State):
    pass


class CancelledState(State):
    pass


def get_state(status: str) -> State:
    # выбираем класс по статусу записи
    states = {
        "new": NewState,
        "awaiting_clarification": AwaitingClarificationState,
        "under_review": UnderReviewState,
        "reviewed": ReviewedState,
        "confirmed": ConfirmedState,
        "rejected": RejectedState,
        "expired": ExpiredState,
        "cancelled": CancelledState,
    }
    if status not in states:
        raise ValueError(f"Неизвестный статус записи: {status}")
    return states[status]()
