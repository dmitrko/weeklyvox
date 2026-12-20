"""Разовый перенос каталога из SQLite (dev.db) в базу из DATABASE_URL (PostgreSQL на сервере).
  python -m tools.copy_catalog /path/to/dev.db
Копирует persons, mentions_daily, mentions_hourly с теми же id; пустую целевую таблицу не перезаписывает."""
import sys

from sqlalchemy import create_engine, func, insert, select, text

from app import models  # noqa: F401
from app.db import Base, engine

src = create_engine(f"sqlite:///{sys.argv[1]}")
for name in ("persons", "mentions_daily", "mentions_hourly"):
    t = Base.metadata.tables[name]
    with engine.begin() as dst:
        if dst.scalar(select(func.count()).select_from(t)):
            print(name, "уже заполнена, пропуск"); continue
        with src.connect() as s:
            rows = [dict(r._mapping) for r in s.execute(select(t))]
        for i in range(0, len(rows), 2000):
            dst.execute(insert(t), rows[i:i + 2000])
        if name == "persons" and engine.dialect.name == "postgresql":
            dst.execute(text("SELECT setval(pg_get_serial_sequence('persons','id'), (SELECT max(id) FROM persons))"))
        print(name, len(rows))
