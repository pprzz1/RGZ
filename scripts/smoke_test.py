import json
import time
from urllib.error import URLError
from urllib.request import Request, urlopen

BASE_URL = "http://127.0.0.1:8000"


def request(method, path, headers=None, body=None):
    data = json.dumps(body).encode("utf-8") if body is not None else None
    headers = headers or {}
    if body is not None:
        headers["Content-Type"] = "application/json"

    req = Request(BASE_URL + path, data=data, headers=headers, method=method)
    with urlopen(req, timeout=5) as response:
        return response.status, json.load(response)


# ждем пока приложение и база запустятся
def wait_for_health():
    for _ in range(30):
        try:
            status, body = request("GET", "/health")
            if status == 200 and body == {"status": "ok", "db": "ok"}:
                return
        except (URLError, TimeoutError, ConnectionResetError):
            pass
        time.sleep(2)

    raise RuntimeError("Приложение или БД не готовы")


def main():
    wait_for_health()
    status, appointment = request(
        "POST",
        "/api/v1/appointments",
        {"X-Role": "patient", "X-Actor": "Smoke patient"},
        {
            "patient_name": "Тестовый пациент",
            "contact": "patient@example.invalid",
            "specialty": "Терапия",
            "doctor_name": "Тестовый врач",
            "requested_at": "2030-01-15T10:00:00+00:00",
            "reason": "Консультация",
        },
    )
    if status != 201 or appointment["status"] != "new":
        raise RuntimeError("Не удалось создать заявку")

    status, appointment = request(
        "POST",
        f"/api/v1/appointments/{appointment['id']}/actions/check_data",
        {"X-Role": "registry", "X-Actor": "Smoke registry"},
        {"comment": "Данные проверены"},
    )
    if status != 200 or appointment["status"] != "under_review":
        raise RuntimeError("Проверка данных заявки не пройдена")

    print("Smoke-тест пройден: /health, создание заявки, проверка данных")


if __name__ == "__main__":
    main()
