"""Задачи для cron:
  python -m app.jobs close   — 00:05 UTC каждый день: детектор аномалий, итоги дня/недели, открыть сегодняшний раунд
  python -m app.jobs purge   — раз в сутки: удалить хеши IP старше 60 дней
"""
import json, sys

from .db import SessionLocal
from .rounds import close_due, purge_ip_hashes

if __name__ == "__main__":
    cmd = sys.argv[1:]
    with SessionLocal() as db:
        if cmd == ["close"]:
            print(json.dumps(close_due(db)))
        elif cmd == ["purge"]:
            print(json.dumps(purge_ip_hashes(db)))
        else:
            sys.exit(__doc__)
