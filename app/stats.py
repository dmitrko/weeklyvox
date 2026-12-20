"""Агрегатные счётчики для страницы «Честность голосования» (fraud_stats). Только агрегаты, без идентификаторов."""
from sqlalchemy import select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from .models import FraudStat


def incr(db: Session, round_id: int, metric: str, n: float = 1) -> None:
    res = db.execute(update(FraudStat).where(FraudStat.round_id == round_id, FraudStat.metric == metric)
                     .values(value=FraudStat.value + n))
    if res.rowcount == 0:
        try:
            db.add(FraudStat(round_id=round_id, metric=metric, value=n))
            db.flush()
        except IntegrityError:  # параллельный запрос создал строку раньше
            db.rollback()
            db.execute(update(FraudStat).where(FraudStat.round_id == round_id, FraudStat.metric == metric)
                       .values(value=FraudStat.value + n))
    db.commit()


def put(db: Session, round_id: int, metric: str, value: float) -> None:
    row = db.get(FraudStat, (round_id, metric))
    if row:
        row.value = value
    else:
        db.add(FraudStat(round_id=round_id, metric=metric, value=value))


def for_round(db: Session, round_id: int) -> dict[str, float]:
    return {m: float(v) for m, v in db.execute(select(FraudStat.metric, FraudStat.value).where(FraudStat.round_id == round_id))}
