"""Комментарии на страницах итогов суток: сортировки и реакции (ТЗ 3.5)."""
from datetime import timedelta
from math import sqrt

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from .models import Person, Reaction, Round, Vote

PAGE = 50
SORTS = ("best", "new", "hot")


def wilson(up: float, down: float, z: float = 1.96) -> float:
    """Нижняя граница доверительного интервала Вильсона (95%) для доли «за»."""
    n = up + down
    if n <= 0:
        return 0.0
    p = up / n
    return (p + z * z / (2 * n) - z * sqrt((p * (1 - p) + z * z / (4 * n)) / n)) / (1 + z * z / n)


def controversy(up: float, down: float) -> float:
    """Спорные: много реакций и обе стороны сопоставимы."""
    if up <= 0 or down <= 0:
        return 0.0
    return (up + down) * (min(up, down) / max(up, down))


def comment_page(db: Session, rnd: Round, kind: str, person_ids: list[int], sort: str, page: int, my_hash: str | None):
    """Комментарии к людям из пятёрки номинации. Голоса с весом 0 (отсеянные детектором) не показываются."""
    col = Vote.plus_comment if kind == "plus" else Vote.minus_comment
    pid = Vote.plus_person_id if kind == "plus" else Vote.minus_person_id
    hid = Vote.plus_hidden if kind == "plus" else Vote.minus_hidden
    if not person_ids:
        return {"items": [], "pages": 0, "page": 1}
    rows = db.execute(select(Vote.id, Vote.token_hash, pid, col, Vote.created_at)
                      .where(Vote.round_id == rnd.id, col.is_not(None), col != "", hid.is_(False), Vote.weight > 0, pid.in_(person_ids))).all()
    ids = [r.id for r in rows]
    up, down, mine = {}, {}, {}
    if ids:
        for vid, val, w in db.execute(select(Reaction.vote_id, Reaction.value, func.sum(Reaction.weight))
                                      .where(Reaction.side == kind, Reaction.vote_id.in_(ids), Reaction.weight > 0)
                                      .group_by(Reaction.vote_id, Reaction.value)):
            (up if val > 0 else down)[vid] = float(w)
        if my_hash:
            mine = dict(db.execute(select(Reaction.vote_id, Reaction.value).where(
                Reaction.side == kind, Reaction.token_hash == my_hash, Reaction.vote_id.in_(ids))).all())
    names = {p.id: p.display_name for p in db.scalars(select(Person).where(Person.id.in_(person_ids)))}
    items = [{"id": r.id, "person_id": getattr(r, pid.key), "person": names.get(getattr(r, pid.key), ""),
              "text": r[3], "created_at": r.created_at, "up": up.get(r.id, 0.0), "down": down.get(r.id, 0.0),
              "mine": mine.get(r.id, 0), "own": r.token_hash == my_hash} for r in rows]
    for it in items:
        it["up_n"], it["down_n"] = round(it["up"]), round(it["down"])
    if sort == "new":
        items.sort(key=lambda i: i["created_at"], reverse=True)
    elif sort == "hot":
        items.sort(key=lambda i: (controversy(i["up"], i["down"]), i["created_at"]), reverse=True)
    else:
        items.sort(key=lambda i: (wilson(i["up"], i["down"]), i["created_at"]), reverse=True)
    pages = max(1, -(-len(items) // PAGE))
    page = min(max(1, page), pages)
    return {"items": items[(page - 1) * PAGE: page * PAGE], "pages": pages, "page": page, "total": len(items)}


def reactions_open(rnd: Round, now) -> bool:
    end = rnd.end_at if rnd.end_at.tzinfo else rnd.end_at.replace(tzinfo=now.tzinfo)
    return rnd.status == "closed" and now <= end + timedelta(days=7)
