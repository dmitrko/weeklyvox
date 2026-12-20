"""Раунды (сутки UTC), закрытие, итоги дня и недели. ТЗ с корректировками 2026-12-20."""
from collections import defaultdict
from datetime import date, datetime, timedelta, timezone

from sqlalchemy import delete, func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from .models import Result, Round, Vote
from .weeks import day_bounds, week_bounds

TOP = 5


def utc_today(now: datetime | None = None) -> date:
    return (now or datetime.now(timezone.utc)).astimezone(timezone.utc).date()


def get_or_create_round(db: Session, now: datetime | None = None) -> Round:
    now = now or datetime.now(timezone.utc)
    day = utc_today(now)
    r = db.scalar(select(Round).where(Round.day == day))
    if r:
        return r
    s, e = day_bounds(now)
    r = Round(day=day, week_start=week_bounds(now)[0].date(), start_at=s, end_at=e, status="open")
    db.add(r)
    try:
        db.commit()
    except IntegrityError:  # параллельный запрос создал раньше
        db.rollback()
        r = db.scalar(select(Round).where(Round.day == day))
    return r


def _rank(totals: dict[int, float]) -> list[tuple[int, float, int]]:
    """[(person, сумма, место)] с ничьёй по правилу 1,1,3; оставляем места <= TOP (при ничьей строк может быть больше)."""
    order = sorted(totals.items(), key=lambda kv: (-kv[1], kv[0]))
    out, prev, rank = [], None, 0
    for i, (pid, v) in enumerate(order, 1):
        if v != prev:
            rank, prev = i, v
        if rank > TOP:
            break
        out.append((pid, v, rank))
    return out


def _store(db: Session, scope: str, period: date, votes_q) -> None:
    db.execute(delete(Result).where(Result.scope == scope, Result.period_start == period))
    for kind, col in (("plus", Vote.plus_person_id), ("minus", Vote.minus_person_id)):
        rows = db.execute(votes_q.with_only_columns(col, func.sum(Vote.weight)).group_by(col)).all()
        totals = {pid: float(w) for pid, w in rows if pid is not None and float(w) > 0}  # голоса с весом 0 (антифрод) не считаются
        all_sum = sum(totals.values()) or 1.0
        for pid, v, rank in _rank(totals):
            db.add(Result(scope=scope, period_start=period, kind=kind, person_id=pid,
                          weighted_votes=v, share=v / all_sum, rank=rank))


def compute_day_results(db: Session, rnd: Round) -> None:
    _store(db, "day", rnd.day, select(Vote).where(Vote.round_id == rnd.id))


def compute_week_results(db: Session, week_start: date) -> None:
    """Неделя вс-сб: сумма взвешенных голосов по всем раундам недели (не число дневных побед)."""
    ids = select(Round.id).where(Round.week_start == week_start)
    _store(db, "week", week_start, select(Vote).where(Vote.round_id.in_(ids)))


def close_due(db: Session, now: datetime | None = None) -> dict:
    """Cron 00:05 UTC: закрыть прошедшие раунды, посчитать итоги дней и завершённых недель, открыть сегодняшний."""
    now = now or datetime.now(timezone.utc)
    today = utc_today(now)
    closed, weeks = 0, set()
    from . import antifraud  # поздний импорт: antifraud использует _rank из этого модуля
    for r in db.scalars(select(Round).where(Round.status == "open", Round.day < today)):
        antifraud.run(db, r)  # сначала веса, потом итог: подсчёт один раз после закрытия (ТЗ 3.7 п.7)
        compute_day_results(db, r)
        r.status, r.closed_at = "closed", now
        weeks.add(r.week_start)
        closed += 1
    db.commit()
    cur_week = week_bounds(now)[0].date()
    for ws in weeks:
        if ws < cur_week:  # неделя завершилась
            compute_week_results(db, ws)
    db.commit()
    get_or_create_round(db, now)
    return {"closed": closed, "weeks": sorted(w.isoformat() for w in weeks if w < cur_week)}


IP_HASH_TTL_DAYS = 60  # ТЗ 3.7 п.8: хеши IP не более 60 дней — указать в Privacy Policy


def purge_ip_hashes(db: Session, now: datetime | None = None) -> dict:
    """Обнуляет ip_hash/net_hash старше 60 дней (голоса и реакции остаются, идентифицирующая часть уходит)."""
    from sqlalchemy import update
    from .models import Reaction
    cut = (now or datetime.now(timezone.utc)) - timedelta(days=IP_HASH_TTL_DAYS)
    v = db.execute(update(Vote).where(Vote.created_at < cut, Vote.ip_hash != "").values(ip_hash="", net_hash=None)).rowcount
    r = db.execute(update(Reaction).where(Reaction.created_at < cut, Reaction.ip_hash != "").values(ip_hash="")).rowcount
    db.commit()
    return {"votes": v, "reactions": r}
