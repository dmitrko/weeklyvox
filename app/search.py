"""Поиск персонажей с автодополнением и транслитерацией (ТЗ 3.2). Каталог мал (500-1000) — индекс в памяти."""
import time
import unicodedata

from sqlalchemy import select
from sqlalchemy.orm import Session

from .models import Person

_RU = dict(zip("абвгдеёжзийклмнопрстуфхцчшщъыьэюя",
               ["a", "b", "v", "g", "d", "e", "e", "zh", "z", "i", "i", "k", "l", "m", "n", "o", "p", "r", "s", "t", "u", "f",
                "kh", "ts", "ch", "sh", "shch", "", "y", "", "e", "yu", "ya"]))


def norm(s: str) -> str:
    s = unicodedata.normalize("NFKD", s.lower())
    s = "".join(c for c in s if not unicodedata.combining(c))
    s = "".join(_RU.get(c, c) for c in s)
    s = s.replace("y", "i").replace("j", "i").replace("kh", "h").replace("ck", "k").replace("w", "v")  # грубая унификация написаний
    return " ".join("".join(c if c.isalnum() else " " for c in s).split())


_idx: list[tuple[int, str, list[str]]] = []
_built = 0.0


def _build(db: Session):
    global _idx, _built
    _idx = []
    for p in db.scalars(select(Person).where(Person.status == "active")):
        keys = {norm(n) for n in [p.display_name, *(p.aliases or [])] if n}
        _idx.append((p.id, p.display_name, sorted(k for k in keys if k)))
    _built = time.time()


def search(db: Session, q: str, limit: int = 8) -> list[int]:
    if not _idx or time.time() - _built > 600:
        _build(db)
    nq = norm(q)
    if len(nq) < 2:
        return []
    qt = nq.split()
    scored = []
    for pid, _, keys in _idx:
        best = 0
        for k in keys:
            if k.startswith(nq):
                best = max(best, 100)
            elif all(any(w.startswith(t) for w in k.split()) for t in qt):
                best = max(best, 80)
            elif nq in k:
                best = max(best, 50)
        if best:
            scored.append((best, pid))
    scored.sort(key=lambda x: (-x[0], x[1]))  # внутри равных — по id; ранжирование по упоминаниям ниже
    return [pid for _, pid in scored[:limit * 3]][:limit]


def reset():
    global _built
    _built = 0.0
