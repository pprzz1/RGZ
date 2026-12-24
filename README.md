# Запись к врачу (вариант 16)

[![CI/CD](https://github.com/pprzz1/RGZ/actions/workflows/pipeline.yml/badge.svg)](https://github.com/pprzz1/RGZ/actions/workflows/pipeline.yml)

РГЗ по дисциплине «Разработка программных приложений».

## Запуск приложения

```powershell
$env:POSTGRES_PASSWORD = Read-Host "Пароль базы данных"
docker compose up -d --build
```

Swagger: http://localhost:8000/docs

Проверка работы приложения: http://localhost:8000/health

## Остановка

```powershell
docker compose down
```

��� ������� ����� Docker � Docker Compose.

��� ������� ����� Docker � Docker Compose.
