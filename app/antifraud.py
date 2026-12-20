"""Детектор аномалий при закрытии раунда (ТЗ 3.7 п.6-7). Пороги не публикуются: константы ниже — только в коде.
Подозрительные голоса получают вес 0,2 (или 0), итог считается один раз после закрытия.
Идемпотентно: каждый запуск начинается с base_weight."""
import re
from collections import defaultdict
from datetime import datetime, timedelta, timezone

from sqlalchemy import select
from sqlalchemy.orm import Session

from . import stats
from .models import Reaction, Round, Vote
from .rounds import _rank

W_SUSPECT = 0.2

NET_MIN, NET_SHARE = 15, 0.03          # всплеск с одной подсети: не менее 15 голосов и 3% раунда
DUP_COMMENT_MIN, DUP_MIN_LEN = 3, 8    # одинаковый комментарий от трёх разных токенов
PAIR_BURST, PAIR_WINDOW = 10, 300      # одна и та же пара «за/против» 10 раз за 5 минут
REACT_TOKEN_BURST, REACT_TOKEN_WINDOW = 15, 60   # токен ставит 15+ реакций за минуту
REACT_IP_DAY = 30                      # 30+ реакций с одного ip_hash за сутки


def _norm(t: str) -> str:
    return re.sub(r"[\W_]+", "", t.lower())


def _ts(d: datetime) -> float:
    return (d if d.tzinfo else d.replace(tzinfo=timezone.utc)).timestamp()


def _top(votes, attr: str, kind: str) -> list[tuple[int, int]]:
    tot = defaultdict(float)
    for v in votes:
        w = float(getattr(v, attr))
        if w > 0:
            tot[v.plus_person_id if kind == "plus" else v.minus_person_id] += w
    return sorted((pid, rk) for pid, _, rk in _rank(tot))


def detect_votes(db: Session, rnd: Round) -> dict:
    votes = list(db.scalars(select(Vote).where(Vote.round_id == rnd.id)))
    factor = {v.id: 1.0 for v in votes}

    def mark(ids, f=W_SUSPECT):
        for i in ids:
            factor[i] = min(factor[i], f)

    # 1. всплеск с одной подсети
    by_net = defaultdict(list)
    for v in votes:
        if v.net_hash:
            by_net[v.net_hash].append(v.id)
    limit = max(NET_MIN, int(NET_SHARE * len(votes)))
    flagged_nets = [ids for ids in by_net.values() if len(ids) >= limit]
    for ids in flagged_nets:
        mark(ids)

    # 2. одинаковые комментарии от разных токенов
    by_text = defaultdict(set)
    for v in votes:
        for c in (v.plus_comment, v.minus_comment):
            if c and len(_norm(c)) >= DUP_MIN_LEN:
                by_text[_norm(c)].add(v.id)
    dup_groups = 0
    for ids in by_text.values():
        if len(ids) >= DUP_COMMENT_MIN:
            mark(ids); dup_groups += 1

    # 3. одна пара «за/против» пачкой за короткое время
    by_pair = defaultdict(list)
    for v in votes:
        if v.plus_person_id is not None and v.minus_person_id is not None:
            by_pair[(v.plus_person_id, v.minus_person_id)].append(v)
    pair_bursts = 0
    for vs in by_pair.values():
        vs.sort(key=lambda v: _ts(v.created_at))
        j = 0
        for i in range(len(vs)):
            while _ts(vs[i].created_at) - _ts(vs[j].created_at) > PAIR_WINDOW:
                j += 1
            if i - j + 1 >= PAIR_BURST:
                mark(v.id for v in vs[j:i + 1])
                pair_bursts += 1

    reduced = 0
    for v in votes:
        v.weight = v.weight_manual if v.weight_manual is not None else round(float(v.base_weight) * factor[v.id], 3)  # ручная правка админа сильнее детектора
        reduced += 1 if float(v.weight) < float(v.base_weight) else 0

    changed = {k: int(_top(votes, "base_weight", k) != _top(votes, "weight", k)) for k in ("plus", "minus")}
    stats.put(db, rnd.id, "votes_reduced", reduced)
    stats.put(db, rnd.id, "net_bursts", len(flagged_nets))
    stats.put(db, rnd.id, "dup_comment_groups", dup_groups)
    stats.put(db, rnd.id, "pair_bursts", pair_bursts)
    stats.put(db, rnd.id, "top5_changed_plus", changed["plus"])
    stats.put(db, rnd.id, "top5_changed_minus", changed["minus"])
    return {"reduced": reduced, **changed}


def detect_reactions(db: Session, rnd: Round) -> int:
    """Реакции, поставленные в сутки rnd.day (они приходят и на комментарии прошлых дней)."""
    a = datetime(rnd.day.year, rnd.day.month, rnd.day.day, tzinfo=timezone.utc)
    rs = list(db.scalars(select(Reaction).where(Reaction.created_at >= a, Reaction.created_at < a + timedelta(days=1))))
    factor = {r.id: 1.0 for r in rs}
    by_tok, by_ip = defaultdict(list), defaultdict(list)
    for r in rs:
        by_tok[r.token_hash].append(r); by_ip[r.ip_hash].append(r)
    for lst in by_tok.values():
        lst.sort(key=lambda r: _ts(r.created_at))
        j = 0
        for i in range(len(lst)):
            while _ts(lst[i].created_at) - _ts(lst[j].created_at) > REACT_TOKEN_WINDOW:
                j += 1
            if i - j + 1 >= REACT_TOKEN_BURST:
                for r in lst[j:i + 1]:
                    factor[r.id] = 0.0
    for lst in by_ip.values():
        if len(lst) >= REACT_IP_DAY:
            for r in lst:
                factor[r.id] = min(factor[r.id], W_SUSPECT)
    reduced = 0
    for r in rs:
        r.weight = round(float(r.base_weight) * factor[r.id], 3)
        reduced += 1 if float(r.weight) < float(r.base_weight) else 0
    stats.put(db, rnd.id, "reactions_reduced", reduced)
    return reduced


def run(db: Session, rnd: Round) -> dict:
    out = detect_votes(db, rnd)
    out["reactions_reduced"] = detect_reactions(db, rnd)
    db.commit()
    return out
