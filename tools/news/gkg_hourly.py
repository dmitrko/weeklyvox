"""Почасовые упоминания персонажей каталога в новостях (GDELT GKG v2.1, файлы каждые 15 мин, бесплатно).

  python -m tools.news.gkg_hourly --hours 24      # бэкфилл/догрузка за последние N часов (идемпотентно)
Запускать по cron раз в час. Хранит 30 суток. Счёт = число статей, где имя встретилось (1 статья = 1).
Сопоставление имён: persons.display_name + persons.aliases + варианты написания из var/catalog/gkg_map.json.
"""
import argparse, csv, io, json, sys, time, zipfile
from collections import defaultdict
from datetime import datetime, timedelta, timezone
from pathlib import Path

import httpx
from sqlalchemy import delete, select

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
from app.db import SessionLocal  # noqa: E402
from app.models import MentionHourly, Person  # noqa: E402

UA = "weeklyvox-catalog/0.1 (https://github.com/dmitrko/weeklyvox)"
URL = "https://data.gdeltproject.org/gdeltv2/{ts}.gkg.csv.zip"
PERSONS_COL, DOC_COL = 11, 4
csv.field_size_limit(10**9)


def norm(s):
    return " ".join(s.lower().split())


def build_name_map(db):
    m, by_q = {}, {}
    for p in db.scalars(select(Person).where(Person.status == "active")):
        by_q[p.wikidata_id] = p.id
        for n in [p.display_name, *(p.aliases or [])]:
            if n and n.isascii():
                m.setdefault(norm(n), p.id)
    gm = ROOT / "var" / "catalog" / "gkg_map.json"  # имя из GKG -> сущность Wikidata
    if gm.exists():
        for name, ent in json.loads(gm.read_text("utf-8")).items():
            if ent and ent["qid"] in by_q:
                m[name] = by_q[ent["qid"]]
    return m


def slots(hours, now=None):
    now = now or datetime.now(timezone.utc)
    end = (now - timedelta(minutes=25)).replace(second=0, microsecond=0)  # файл публикуется с задержкой
    end -= timedelta(minutes=end.minute % 15)
    t = end - timedelta(hours=hours)
    while t <= end:
        yield t
        t += timedelta(minutes=15)


def count_file(client, ts, name_map):
    r = client.get(URL.format(ts=f"{ts:%Y%m%d%H%M%S}"))
    if r.status_code != 200:
        return None
    z = zipfile.ZipFile(io.BytesIO(r.content))
    text = io.TextIOWrapper(z.open(z.namelist()[0]), encoding="utf-8", errors="replace", newline="")
    docs = defaultdict(set)
    for row in csv.reader(text, delimiter="\t", quoting=csv.QUOTE_NONE):
        if len(row) <= PERSONS_COL or not row[PERSONS_COL]:
            continue
        for n in row[PERSONS_COL].split(";"):
            pid = name_map.get(norm(n))
            if pid:
                docs[pid].add(row[DOC_COL])
    return {pid: len(d) for pid, d in docs.items()}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--hours", type=int, default=24)
    a = ap.parse_args()
    with SessionLocal() as db, httpx.Client(headers={"User-Agent": UA}, timeout=60) as client:
        nm = build_name_map(db)
        print(f"имён в карте: {len(nm)}", file=sys.stderr)
        # (час -> person -> count); уже загруженные часы пересчитываем целиком, чтобы не дублировать
        per_hour, got = defaultdict(lambda: defaultdict(int)), defaultdict(int)
        for ts in slots(a.hours):
            c = count_file(client, ts, nm)
            if c is None:
                continue  # файла ещё нет/пропущен — не страшно
            h = ts.replace(minute=0)
            got[h] += 1
            for pid, n in c.items():
                per_hour[h][pid] += n
        # неполный текущий час не записываем: иначе облако "прыгает"; пишем только часы, где есть все 4 файла
        done = [h for h, k in got.items() if k == 4]
        for h in done:
            db.execute(delete(MentionHourly).where(MentionHourly.hour == h))
            db.add_all(MentionHourly(person_id=pid, hour=h, count=n) for pid, n in per_hour[h].items())
        db.execute(delete(MentionHourly).where(MentionHourly.hour < datetime.now(timezone.utc) - timedelta(days=30)))
        db.commit()
        print(f"часов записано: {len(done)} из {len(got)} затронутых", file=sys.stderr)


if __name__ == "__main__":
    main()
