from datetime import datetime
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.exc import SQLAlchemyError

PREFIX = "/api/v1/appointments"


def headers(role):
    return {"X-Role": role, "X-Actor": f"test-{role}"}


def complete_data():
    return {
        "patient_name": "Тестовый пациент",
        "contact": "test@example.invalid",
        "specialty": "Терапия",
        "doctor_name": "Тестовый врач",
        "requested_at": "2027-01-15T10:00:00+00:00",
        "reason": "Плановый осмотр",
    }


def create(client, data=None):
    if data is None:
        data = complete_data()
    response = client.post(PREFIX, json=data, headers=headers("patient"))
    assert response.status_code == 201, response.text
    return response.json()


def action(client, appointment_id, name, role, data=None):
    return client.post(
        f"{PREFIX}/{appointment_id}/actions/{name}",
        headers=headers(role),
        json={} if data is None else data,
    )


def apply(client, appointment_id, name, role, expected_status, data=None):
    response = action(client, appointment_id, name, role, data)
    assert response.status_code == 200, response.text
    appointment = response.json()
    assert appointment["status"] == expected_status
    return appointment


def history(client, appointment_id):
    response = client.get(f"{PREFIX}/{appointment_id}/history")
    assert response.status_code == 200
    return response.json()


def assert_error(response, code):
    assert response.status_code == code, response.text
    error = response.json()
    assert set(error) == {"error", "detail"}
    assert isinstance(error["error"], str) and error["error"]
    assert isinstance(error["detail"], str) and error["detail"]


def test_create_and_history(client):
    appointment = create(client)
    appointment_id = appointment["id"]
    assert appointment["status"] == "new"
    assert appointment["number"] == "AP-" + appointment_id.replace("-", "")[:12].upper()
    assert appointment["slot_available"] is None
    assert appointment["doctor_available"] is None
    fetched = client.get(f"{PREFIX}/{appointment_id}")
    assert fetched.status_code == 200
    assert fetched.json() == appointment
    records = history(client, appointment_id)
    assert len(records) == 1
    assert records[0]["appointment_id"] == appointment_id
    assert records[0]["action"] == "create"
    assert records[0]["from_status"] is None
    assert records[0]["to_status"] == "new"
    assert records[0]["actor_role"] == "patient"
    assert records[0]["actor"] == "test-patient"


@pytest.mark.parametrize("slot_available,doctor_available", [
    (True, True), (False, True), (True, False), (False, False),
])
@pytest.mark.parametrize("doctor_first", [False, True])
def test_review_in_both_orders(client, slot_available, doctor_available, doctor_first):
    appointment_id = create(client)["id"]
    apply(client, appointment_id, "check_data", "registry", "under_review")

    checks = [
        ("check_slot", "registry", {"slot_available": slot_available}),
        ("check_doctor", "doctor", {"doctor_available": doctor_available}),
    ]
    if doctor_first:
        checks.reverse()

    first_name, first_role, first_data = checks[0]
    partial = apply(client, appointment_id, first_name, first_role, "under_review", first_data)
    first_field = next(iter(first_data))
    other_field = next(iter(checks[1][2]))
    assert partial[first_field] == first_data[first_field]
    assert partial[other_field] is None
    # результат проверки должен попасть в историю даже без смены статуса
    recorded = history(client, appointment_id)
    assert len(recorded) == 3
    assert recorded[-1]["action"] == first_name
    assert recorded[-1]["from_status"] == "under_review"
    assert recorded[-1]["to_status"] == "under_review"

    assert_error(action(client, appointment_id, first_name, first_role, first_data), 422)
    assert len(history(client, appointment_id)) == 3

    second_name, second_role, second_data = checks[1]
    reviewed = apply(client, appointment_id, second_name, second_role, "reviewed", second_data)
    assert reviewed["slot_available"] is slot_available
    assert reviewed["doctor_available"] is doctor_available

    if slot_available and doctor_available:
        denied_action, final_action, final_status = "reject", "confirm", "confirmed"
    else:
        denied_action, final_action, final_status = "confirm", "reject", "rejected"

    assert_error(action(client, appointment_id, denied_action, "system"), 422)
    apply(client, appointment_id, final_action, "system", final_status, {"comment": "Review finished"})
    records = history(client, appointment_id)
    assert [record["action"] for record in records] == [
        "create", "check_data", first_name, second_name, final_action,
    ]
    assert records[-1]["comment"] == "Review finished"
    assert records[-1]["from_status"] == "reviewed"
    assert records[-1]["to_status"] == final_status
    assert_terminal(client, appointment_id)


def assert_terminal(client, appointment_id):
    for role in ("patient", "registry", "doctor", "system"):
        response = client.get(
            f"{PREFIX}/{appointment_id}/actions",
            headers={"X-Role": role},
        )
        assert response.status_code == 200
        assert response.json() == {"actions": []}
    assert_error(action(client, appointment_id, "cancel", "patient"), 409)


def test_clarify_and_resubmit(client):
    data = {"patient_name": "Тестовый пациент", "contact": "test@example.invalid"}
    appointment_id = create(client, data)["id"]
    apply(client, appointment_id, "check_data", "registry", "awaiting_clarification")
    response = client.get(f"{PREFIX}/{appointment_id}/actions", headers=headers("patient"))
    assert response.status_code == 200
    assert set(response.json()["actions"]) == {"resubmit", "cancel"}
    assert_error(action(client, appointment_id, "resubmit", "patient"), 422)
    assert_error(action(client, appointment_id, "resubmit", "patient", {"slot_available": True}), 422)
    missing = {key: value for key, value in complete_data().items() if key not in data}
    resubmitted = apply(client, appointment_id, "resubmit", "patient", "new", missing)
    assert resubmitted["specialty"] == missing["specialty"]
    apply(client, appointment_id, "check_data", "registry", "under_review")
    assert [record["to_status"] for record in history(client, appointment_id)] == [
        "new", "awaiting_clarification", "new", "under_review",
    ]


def test_clarification_expiry(client):
    appointment_id = create(client, {"patient_name": "Test", "contact": "test"})["id"]
    apply(client, appointment_id, "check_data", "registry", "awaiting_clarification")
    assert_error(action(client, appointment_id, "expire", "patient"), 403)
    apply(client, appointment_id, "expire", "system", "expired")
    assert_terminal(client, appointment_id)
    assert len(history(client, appointment_id)) == 3


@pytest.mark.parametrize("stage", ["new", "awaiting_clarification", "under_review", "reviewed"])
def test_patient_cancel(client, stage):
    data = None
    if stage == "awaiting_clarification":
        data = {"patient_name": "Test", "contact": "test"}
    appointment_id = create(client, data)["id"]
    if stage != "new":
        check_status = "awaiting_clarification" if stage == "awaiting_clarification" else "under_review"
        apply(client, appointment_id, "check_data", "registry", check_status)
    if stage == "reviewed":
        apply(client, appointment_id, "check_slot", "registry", "under_review", {"slot_available": True})
        apply(client, appointment_id, "check_doctor", "doctor", "reviewed", {"doctor_available": True})
    apply(client, appointment_id, "cancel", "patient", "cancelled")
    assert_terminal(client, appointment_id)
    assert history(client, appointment_id)[-1]["from_status"] == stage


def test_invalid_action_role_and_state(client):
    appointment = create(client)
    appointment_id = appointment["id"]
    assert_error(action(client, appointment_id, "check_data", "patient"), 403)
    assert_error(action(client, appointment_id, "check_data", "unknown"), 403)
    assert_error(action(client, appointment_id, "confirm", "system"), 409)
    assert_error(action(client, appointment_id, "unknown", "patient"), 409)
    assert_error(action(client, appointment_id, "check_data", "registry", {"specialty": "Test"}), 422)
    assert len(history(client, appointment_id)) == 1
    assert client.get(f"{PREFIX}/{appointment_id}").json() == appointment


def test_validation_and_missing_record(client):
    response = client.post(PREFIX, json={"patient_name": "Test"}, headers=headers("patient"))
    assert_error(response, 422)
    assert_error(client.post(PREFIX, json={**complete_data(), "extra": 1}, headers=headers("patient")), 422)
    assert_error(client.post(PREFIX, json=complete_data(), headers=headers("doctor")), 403)
    assert_error(client.post(PREFIX, json=complete_data()), 422)
    assert_error(client.get(f"{PREFIX}/bad-id"), 422)
    assert_error(client.get(f"{PREFIX}/{uuid4()}"), 404)
    appointment_id = create(client)["id"]
    apply(client, appointment_id, "check_data", "registry", "under_review")
    assert_error(action(client, appointment_id, "check_slot", "registry", {"slot_available": "true"}), 422)
    assert_error(action(client, appointment_id, "check_slot", "registry"), 422)
    assert_error(action(client, appointment_id, "check_slot", "registry", {"slot_available": None}), 422)
    assert len(history(client, appointment_id)) == 2


def test_list_filters_and_pagination(client):
    specialty = f"test-{uuid4()}"
    data = {**complete_data(), "specialty": specialty}
    first = create(client, data)
    second = create(client, data)
    third = create(client, data)
    create(client, {**data, "specialty": f"other-{uuid4()}"})
    apply(client, second["id"], "cancel", "patient", "cancelled")
    apply(client, third["id"], "check_data", "registry", "under_review")

    filters = [("specialty", specialty), ("status", "new"), ("status", "cancelled")]
    response = client.get(PREFIX, params=filters + [("limit", 1), ("offset", 0)])
    assert response.status_code == 200
    assert response.json()["total"] == 2
    assert [item["id"] for item in response.json()["items"]] == [second["id"]]
    response = client.get(PREFIX, params=filters + [("limit", 1), ("offset", 1)])
    assert response.status_code == 200
    assert response.json()["total"] == 2
    assert [item["id"] for item in response.json()["items"]] == [first["id"]]

    start = datetime.fromisoformat(second["created_at"])
    end = datetime.fromisoformat(third["created_at"])
    response = client.get(PREFIX, params={
        "specialty": specialty, "created_from": start.isoformat(), "created_to": end.isoformat(),
    })
    assert response.status_code == 200
    assert response.json()["total"] == 2
    assert {item["id"] for item in response.json()["items"]} == {second["id"], third["id"]}
    for params in ({"status": "invalid"}, {"limit": 0}, {"offset": -1},
                   {"created_from": end.isoformat(), "created_to": start.isoformat()}):
        assert_error(client.get(PREFIX, params=params), 422)


def test_health(client):
    response = client.get("/health")
    assert response.status_code == 200
    assert response.json() == {"status": "ok", "db": "ok"}


def test_health_database_unavailable():
    from app.db import get_db
    from app.main import app

    class BrokenSession:
        def execute(self, statement):
            raise SQLAlchemyError("Database unavailable in this test")

    def unavailable_db():
        yield BrokenSession()

    # имитируем ошибку базы без ее остановки
    app.dependency_overrides[get_db] = unavailable_db
    try:
        with TestClient(app) as client:
            response = client.get("/health")
        assert_error(response, 503)
    finally:
        app.dependency_overrides.pop(get_db, None)
