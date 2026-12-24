from app.db import engine
from app.models import Base


if __name__ == "__main__":
    # создаем таблицы из моделей если их еще нет
    Base.metadata.create_all(engine)
