"""API голосования. Ни один ответ здесь не содержит счётчиков голосов (ТЗ 3.1, 7)."""
from datetime import datetime, timedelta, timezone

from fastapi import APIRouter, Depends, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from . import search as psearch
from . import stats
from .config import settings
from .db import get_db
from .filters import clean_comment
from .models import AdminLog, Person, Reaction, Report, Round, TakedownRequest, Vote
from .rounds import get_or_create_round
from .security import (altcha_challenge, altcha_verify, ip_hash, client_ip, post_limit_ip,
                       net_hash, post_limit_token, same_origin, token_from_request, token_hash)

router = APIRouter()


def person_dto(p: Person) -> dict:
    return {"id": p.id, "name": p.display_name, "description": p.description[:90],
            "photo": f"/photos/{p.photo_path}_200.webp" if p.photo_path else None}


@router.get("/api/persons")
def api_persons(q: str = "", db: Session = Depends(get_db)):
    ids = psearch.search(db, q)
    by_id = {p.id: p for p in db.scalars(select(Person).where(Person.id.in_(ids)))} if ids else {}
    return JSONResponse([person_dto(by_id[i]) for i in ids if i in by_id], headers={"Cache-Control": "public, max-age=60"})


@router.get("/api/altcha")
def api_altcha():
    return JSONResponse(altcha_challenge(), headers={"Cache-Control": "no-store"})


class VoteIn(BaseModel):
    plus_id: int | None = None   # номинации независимы: достаточно одной
    minus_id: int | None = None
    plus_comment: str | None = None
    minus_comment: str | None = None
    altcha: str | None = None
    token: str | None = None  # копия из localStorage на случай пропавшей cookie


def err(code: str, status: int = 400):
    return JSONResponse({"ok": False, "error": code}, status_code=status)


# причина отказа -> группа для страницы «Честность голосования»
_REJECT_GROUP = {"captcha": "rej_captcha", "already_voted": "rej_repeat", "ip_limit": "rej_ip", "rate_limited": "rej_ip"}


def _reject(db: Session, rnd: Round | None, code: str, status: int = 400):
    if rnd is not None:
        stats.incr(db, rnd.id, _REJECT_GROUP.get(code, "rej_other"))
    return err(code, status)


@router.post("/api/vote")
def api_vote(body: VoteIn, request: Request, db: Session = Depends(get_db)):
    now = datetime.now(timezone.utc)
    if not same_origin(request):
        return err("forbidden", 403)
    rnd = get_or_create_round(db, now)  # время решает сервер (ТЗ 3.1)
    stats.incr(db, rnd.id, "attempts")
    ip = client_ip(request)
    _, tok = token_from_request(request, body.token)
    if not tok:
        return _reject(db, rnd, "no_token")
    th, ih = token_hash(tok), ip_hash(ip, now)
    if not post_limit_ip.allow(ip) or not post_limit_token.allow(th):
        return _reject(db, rnd, "rate_limited", 429)
    if not altcha_verify(body.altcha):
        return _reject(db, rnd, "captcha")
    plus, minus = body.plus_id, body.minus_id
    if plus is None and minus is None:
        return _reject(db, rnd, "pick")
    if plus is not None and plus == minus:
        return _reject(db, rnd, "same_person")
    wanted = {x for x in (plus, minus) if x is not None}
    persons = {p.id for p in db.scalars(select(Person).where(Person.id.in_(wanted), Person.status == "active"))}
    if wanted - persons:
        return _reject(db, rnd, "unknown_person")
    plus_c, e1 = clean_comment(body.plus_comment) if plus is not None else (None, None)
    minus_c, e2 = clean_comment(body.minus_comment) if minus is not None else (None, None)
    if e1 or e2:
        return _reject(db, rnd, e1 or e2)
    if rnd.status != "open":
        return _reject(db, rnd, "closed")
    old = db.scalar(select(Vote).where(Vote.round_id == rnd.id, Vote.token_hash == th))
    if old:
        # дозаполнение второй номинации: уже поданная сторона не меняется, голос остаётся одной строкой
        if (plus is not None and old.plus_person_id is not None) or (minus is not None and old.minus_person_id is not None):
            return _reject(db, rnd, "already_voted", 409)
        if (plus is not None and plus == old.minus_person_id) or (minus is not None and minus == old.plus_person_id):
            return _reject(db, rnd, "same_person")
        if plus is not None:
            old.plus_person_id, old.plus_comment = plus, plus_c
        if minus is not None:
            old.minus_person_id, old.minus_comment = minus, minus_c
        db.commit()
        stats.incr(db, rnd.id, "accepted")
        return {"ok": True}
    if db.scalar(select(func.count()).select_from(Vote).where(Vote.round_id == rnd.id, Vote.ip_hash == ih)) >= settings.max_votes_per_ip_day:
        return _reject(db, rnd, "ip_limit", 429)
    young = (now.timestamp() - tok["t"]) < settings.young_token_seconds
    w = settings.young_token_weight if young else 1.0
    db.add(Vote(round_id=rnd.id, token_hash=th, ip_hash=ih, net_hash=net_hash(ip, now), plus_person_id=plus,
                minus_person_id=minus, plus_comment=plus_c, minus_comment=minus_c, base_weight=w, weight=w))
    try:
        db.commit()
    except Exception:  # уникальность (round_id, token_hash) при гонке
        db.rollback()
        return _reject(db, rnd, "already_voted", 409)
    stats.incr(db, rnd.id, "accepted")
    return {"ok": True}


class ReactionIn(BaseModel):
    vote_id: int
    side: str       # plus | minus — чей комментарий
    value: int      # 1 лайк, -1 дизлайк, 0 снять реакцию
    token: str | None = None


REACTION_WINDOW = timedelta(days=7)  # ТЗ 3.5: реакции открыты 7 суток после закрытия


@router.post("/api/reactions")
def api_reactions(body: ReactionIn, request: Request, db: Session = Depends(get_db)):
    now = datetime.now(timezone.utc)
    if not same_origin(request):
        return err("forbidden", 403)
    if body.side not in ("plus", "minus") or body.value not in (-1, 0, 1):
        return err("bad_request")
    ip = client_ip(request)
    _, tok = token_from_request(request, body.token)
    if not tok:
        return err("no_token")
    th, ih = token_hash(tok), ip_hash(ip, now)
    if not post_limit_ip.allow(ip) or not post_limit_token.allow(th):
        return err("rate_limited", 429)
    v = db.get(Vote, body.vote_id)
    text = None if not v else (v.plus_comment if body.side == "plus" else v.minus_comment)
    if not v or not text:
        return err("not_found", 404)
    rnd = db.get(Round, v.round_id)
    # комментарии скрыты до закрытия раунда, реакции — 7 суток после закрытия
    end = rnd.end_at if rnd.end_at.tzinfo else rnd.end_at.replace(tzinfo=timezone.utc)
    if rnd.status != "closed" or now > end + REACTION_WINDOW:
        return err("closed")
    if v.token_hash == th:
        return err("own_comment")
    r = db.scalar(select(Reaction).where(Reaction.vote_id == v.id, Reaction.side == body.side, Reaction.token_hash == th))
    if body.value == 0:
        if r:
            db.delete(r)
    else:
        young = (now.timestamp() - tok["t"]) < settings.young_token_seconds
        w = settings.young_token_weight if young else 1.0
        if r:  # смена реакции; каждое изменение логируется временем и весом
            r.value, r.base_weight, r.weight, r.ip_hash, r.created_at = body.value, w, w, ih, now
        else:
            db.add(Reaction(vote_id=v.id, side=body.side, token_hash=th, ip_hash=ih, value=body.value, base_weight=w, weight=w, created_at=now))
    db.commit()
    return {"ok": True}


class ReportIn(BaseModel):
    vote_id: int
    side: str
    reason: str = ""
    token: str | None = None


@router.post("/api/report")
def api_report(request: Request, body: ReportIn, db: Session = Depends(get_db)):
    """Жалоба на комментарий (DSA, механизм уведомлений). report_hide_threshold жалоб от разных токенов скрывают его до решения админа."""
    if not same_origin(request):
        return err("forbidden", 403)
    if body.side not in ("plus", "minus"):
        return err("bad_request")
    ip = client_ip(request)
    _, tok = token_from_request(request, body.token)
    if not tok:
        return err("no_token")
    th = token_hash(tok)
    if not post_limit_ip.allow(ip) or not post_limit_token.allow(th):
        return err("rate_limited", 429)
    v = db.get(Vote, body.vote_id)
    text = None if not v else (v.plus_comment if body.side == "plus" else v.minus_comment)
    if not v or not text:
        return err("not_found", 404)
    if db.get(Round, v.round_id).status != "closed":
        return err("closed")  # комментарии открытых суток никому не видны
    if v.token_hash == th:
        return err("own_comment")
    if not db.scalar(select(Report.id).where(Report.vote_id == v.id, Report.side == body.side, Report.token_hash == th)):
        db.add(Report(vote_id=v.id, side=body.side, token_hash=th, reason=body.reason[:500]))
        db.flush()
        n = db.scalar(select(func.count()).select_from(Report).where(Report.vote_id == v.id, Report.side == body.side, Report.status == "new"))
        if n >= settings.report_hide_threshold and not getattr(v, f"{body.side}_hidden"):
            setattr(v, f"{body.side}_hidden", True)
            db.add(AdminLog(admin_id=0, action="auto_hide", target=f"vote:{v.id}:{body.side}", reason=f"{n} жалоб"))
        db.commit()
    return {"ok": True}


class TakedownIn(BaseModel):
    person_id: int
    message: str
    contact: str = ""


@router.post("/api/takedown")
def api_takedown(request: Request, body: TakedownIn, db: Session = Depends(get_db)):
    """Запрос на удаление/исправление данных о человеке (DSA/GDPR). Контакт необязателен."""
    if not same_origin(request):
        return err("forbidden", 403)
    if not post_limit_ip.allow("tk" + client_ip(request)):
        return err("rate_limited", 429)
    msg = body.message.strip()
    if not (10 <= len(msg) <= 2000) or len(body.contact) > 200 or not db.get(Person, body.person_id):
        return err("bad_request")
    db.add(TakedownRequest(person_id=body.person_id, message=msg, contact=body.contact.strip()))
    db.commit()
    return {"ok": True}
