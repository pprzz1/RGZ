import os
from collections.abc import Iterator

from sqlalchemy import URL, create_engine
from sqlalchemy.orm import DeclarativeBase, Session, sessionmaker


class Base(DeclarativeBase):
    pass


password = os.environ.get("POSTGRES_PASSWORD")
if not password:
    raise RuntimeError("POSTGRES_PASSWORD environment variable is required")

# берем пароль из окружения и собираем адрес базы
database_url = URL.create(
    "postgresql+psycopg",
    username="postgres",
    password=password,
    host=os.environ.get("POSTGRES_HOST", "db"),
    port=5432,
    database="appointments",
)
engine = create_engine(database_url)
SessionLocal = sessionmaker(bind=engine)


def get_db() -> Iterator[Session]:
    # открываем сессию базы на время запроса
    with SessionLocal() as session:
        yield session
