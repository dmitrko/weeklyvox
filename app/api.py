"""API голосования. Ни один ответ здесь не содержит счётчиков голосов (ТЗ 3.1, 7)."""
from datetime import datetime, timezone

from fastapi import APIRouter, Depends, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from . import search as psearch
from .config import settings
from .db import get_db
from .filters import clean_comment
from .models import Person, Round, Vote
from .rounds import get_or_create_round
from .security import (altcha_challenge, altcha_verify, ip_hash, client_ip, post_limit_ip,
                       post_limit_token, same_origin, token_from_request, token_hash)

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
    plus_id: int
    minus_id: int
    plus_comment: str | None = None
    minus_comment: str | None = None
    altcha: str | None = None
    token: str | None = None  # копия из localStorage на случай пропавшей cookie


def err(code: str, status: int = 400):
    return JSONResponse({"ok": False, "error": code}, status_code=status)


@router.post("/api/vote")
def api_vote(body: VoteIn, request: Request, db: Session = Depends(get_db)):
    now = datetime.now(timezone.utc)
    if not same_origin(request):
        return err("forbidden", 403)
    ip = client_ip(request)
    _, tok = token_from_request(request, body.token)
    if not tok:
        return err("no_token")
    th, ih = token_hash(tok), ip_hash(ip, now)
    if not post_limit_ip.allow(ip) or not post_limit_token.allow(th):
        return err("rate_limited", 429)
    if not altcha_verify(body.altcha):
        return err("captcha")
    if body.plus_id == body.minus_id:
        return err("same_person")
    persons = {p.id for p in db.scalars(select(Person).where(Person.id.in_([body.plus_id, body.minus_id]), Person.status == "active"))}
    if body.plus_id not in persons or body.minus_id not in persons:
        return err("unknown_person")
    plus_c, e1 = clean_comment(body.plus_comment)
    minus_c, e2 = clean_comment(body.minus_comment)
    if e1 or e2:
        return err(e1 or e2)
    rnd = get_or_create_round(db, now)
    if rnd.status != "open":  # время решает сервер (ТЗ 3.1)
        return err("closed")
    if db.scalar(select(Vote.id).where(Vote.round_id == rnd.id, Vote.token_hash == th)):
        return err("already_voted", 409)
    if db.scalar(select(func.count()).select_from(Vote).where(Vote.round_id == rnd.id, Vote.ip_hash == ih)) >= settings.max_votes_per_ip_day:
        return err("ip_limit", 429)
    young = (now.timestamp() - tok["t"]) < settings.young_token_seconds
    db.add(Vote(round_id=rnd.id, token_hash=th, ip_hash=ih, plus_person_id=body.plus_id, minus_person_id=body.minus_id,
                plus_comment=plus_c, minus_comment=minus_c, weight=settings.young_token_weight if young else 1.0))
    try:
        db.commit()
    except Exception:  # уникальность (round_id, token_hash) при гонке
        db.rollback()
        return err("already_voted", 409)
    return {"ok": True}
