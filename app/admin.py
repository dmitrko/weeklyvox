"""Админка: вход по логину и TOTP, очередь жалоб, запросы на удаление, ручной вес, журнал. ТЗ 3.9.
Создание админа: python -m app.admin create <login> (секрет выводится один раз в консоль)."""
import base64, hashlib, hmac, secrets, struct, sys, time
from datetime import datetime, timezone

from fastapi import APIRouter, Depends, Form, HTTPException, Request
from fastapi.responses import HTMLResponse, RedirectResponse
from fastapi.templating import Jinja2Templates
from itsdangerous import BadSignature, URLSafeTimedSerializer
from pathlib import Path
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from . import search as psearch
from .config import settings
from .db import SessionLocal, get_db
from .models import Admin, AdminLog, Person, Report, Result, Round, TakedownRequest, Vote
from .rounds import compute_day_results, compute_week_results
from .security import RateLimiter, client_ip, same_origin

router = APIRouter(prefix="/admin")
templates = Jinja2Templates(directory=Path(__file__).parent / "templates")
_ser = URLSafeTimedSerializer(settings.secret_key, salt="admin-session")
login_limit = RateLimiter(5, 300)
COOKIE = "adm"


def totp(secret: str, at: float | None = None) -> str:
    key = base64.b32decode(secret)
    counter = int((at if at is not None else time.time()) // 30)
    h = hmac.new(key, struct.pack(">Q", counter), hashlib.sha1).digest()
    o = h[-1] & 15
    return f"{(struct.unpack('>I', h[o:o + 4])[0] & 0x7fffffff) % 1000000:06d}"


def totp_ok(secret: str, code: str) -> bool:
    code = code.strip()
    return any(hmac.compare_digest(totp(secret, time.time() + d * 30), code) for d in (-1, 0, 1))


def current_admin(request: Request, db: Session = Depends(get_db)) -> Admin:
    try:
        aid = _ser.loads(request.cookies.get(COOKIE, ""), max_age=settings.admin_session_hours * 3600)
    except BadSignature:
        raise HTTPException(status_code=303, headers={"Location": "/admin/login"})
    a = db.get(Admin, aid)
    if not a:
        raise HTTPException(status_code=303, headers={"Location": "/admin/login"})
    return a


def log(db: Session, admin_id: int, action: str, target: str, reason: str = ""):
    db.add(AdminLog(admin_id=admin_id, action=action, target=target, reason=reason[:1000]))


def page(request: Request, name: str, **ctx):
    return templates.TemplateResponse(request, name, ctx)


def post_guard(request: Request):
    if not same_origin(request):
        raise HTTPException(403)


@router.get("/login", response_class=HTMLResponse)
def login_form(request: Request):
    return page(request, "admin/login.html", error=None)


@router.post("/login", response_class=HTMLResponse)
def login(request: Request, login: str = Form(...), code: str = Form(...), db: Session = Depends(get_db)):
    post_guard(request)
    if not login_limit.allow(client_ip(request)):
        return page(request, "admin/login.html", error="Слишком много попыток, подождите 5 минут")
    a = db.scalar(select(Admin).where(Admin.login == login))
    if not a or not totp_ok(a.totp_secret, code):
        return page(request, "admin/login.html", error="Неверный логин или код")
    log(db, a.id, "login", a.login)
    db.commit()
    r = RedirectResponse("/admin", status_code=303)
    r.set_cookie(COOKIE, _ser.dumps(a.id), max_age=settings.admin_session_hours * 3600, httponly=True, samesite="strict")
    return r


@router.post("/logout")
def logout(request: Request):
    post_guard(request)
    r = RedirectResponse("/admin/login", status_code=303)
    r.delete_cookie(COOKIE)
    return r


@router.get("", response_class=HTMLResponse)
def dashboard(request: Request, a: Admin = Depends(current_admin), db: Session = Depends(get_db)):
    n_rep = db.scalar(select(func.count(func.distinct(Report.vote_id * 2 + (Report.side == "minus")))).where(Report.status == "new")) or 0
    n_tk = db.scalar(select(func.count()).select_from(TakedownRequest).where(TakedownRequest.status == "new")) or 0
    return page(request, "admin/dashboard.html", a=a, n_rep=n_rep, n_tk=n_tk)


def _side(v: Vote, side: str):
    return (v.plus_comment, v.plus_person_id, v.plus_hidden) if side == "plus" else (v.minus_comment, v.minus_person_id, v.minus_hidden)


@router.get("/reports", response_class=HTMLResponse)
def reports(request: Request, a: Admin = Depends(current_admin), db: Session = Depends(get_db)):
    groups = db.execute(select(Report.vote_id, Report.side, func.count()).where(Report.status == "new")
                        .group_by(Report.vote_id, Report.side).order_by(func.count().desc())).all()
    hidden = db.scalars(select(Vote).where((Vote.plus_hidden.is_(True)) | (Vote.minus_hidden.is_(True))).limit(200)).all()

    def item(v, side, n=None):
        text, pid, hid = _side(v, side)
        p = db.get(Person, pid) if pid is not None else None
        return {"vote_id": v.id, "side": side, "text": text, "person": p.display_name if p else "", "hidden": hid, "n": n}
    q = [item(db.get(Vote, vid), side, n) for vid, side, n in groups]
    hs = [item(v, s) for v in hidden for s in ("plus", "minus") if _side(v, s)[2]]
    return page(request, "admin/reports.html", a=a, queue=q, hidden=hs)


@router.post("/comment")
def comment_action(request: Request, vote_id: int = Form(...), side: str = Form(...), action: str = Form(...),
                   reason: str = Form(""), a: Admin = Depends(current_admin), db: Session = Depends(get_db)):
    post_guard(request)
    v = db.get(Vote, vote_id)
    if not v or side not in ("plus", "minus") or action not in ("hide", "restore", "dismiss"):
        raise HTTPException(400)
    if action in ("hide", "restore"):
        setattr(v, f"{side}_hidden", action == "hide")
    for r in db.scalars(select(Report).where(Report.vote_id == vote_id, Report.side == side, Report.status == "new")):
        r.status = "reviewed"
    log(db, a.id, f"comment_{action}", f"vote:{vote_id}:{side}", reason)
    db.commit()
    return RedirectResponse("/admin/reports", status_code=303)


@router.get("/takedowns", response_class=HTMLResponse)
def takedowns(request: Request, a: Admin = Depends(current_admin), db: Session = Depends(get_db)):
    rows = db.execute(select(TakedownRequest, Person).join(Person, Person.id == TakedownRequest.person_id)
                      .order_by(TakedownRequest.status, TakedownRequest.created_at.desc()).limit(200)).all()
    return page(request, "admin/takedowns.html", a=a, rows=rows)


@router.post("/takedown/{tid}")
def takedown_action(tid: int, request: Request, action: str = Form(...), reason: str = Form(""),
                    a: Admin = Depends(current_admin), db: Session = Depends(get_db)):
    post_guard(request)
    t = db.get(TakedownRequest, tid)
    if not t or action not in ("hide", "restore", "reject"):
        raise HTTPException(400)
    p = db.get(Person, t.person_id)
    if action == "hide":
        p.status = "hidden"
    elif action == "restore":
        p.status = "active"
    t.status = "done" if action != "reject" else "rejected"
    log(db, a.id, f"person_{action}", f"person:{p.id}", reason)
    db.commit()
    psearch.reset()
    return RedirectResponse("/admin/takedowns", status_code=303)


@router.get("/weight", response_class=HTMLResponse)
def weight_form(request: Request, a: Admin = Depends(current_admin), msg: str = ""):
    return page(request, "admin/weight.html", a=a, msg=msg)


@router.post("/weight")
def weight_set(request: Request, vote_id: int = Form(...), weight: str = Form(""), reason: str = Form(...),
               a: Admin = Depends(current_admin), db: Session = Depends(get_db)):
    """Ручной вес голоса (пусто = вернуть автоматический). Детектор ручную правку не затирает; итоги пересчитываются."""
    post_guard(request)
    v = db.get(Vote, vote_id)
    if not v or not reason.strip():
        return RedirectResponse("/admin/weight?msg=Голос+не+найден+или+нет+причины", status_code=303)
    try:
        w = None if weight.strip() == "" else min(1.0, max(0.0, float(weight.replace(",", "."))))
    except ValueError:
        return RedirectResponse("/admin/weight?msg=Вес+должен+быть+числом+от+0+до+1", status_code=303)
    v.weight_manual = w
    v.weight = w if w is not None else v.base_weight
    log(db, a.id, "vote_weight", f"vote:{vote_id}", f"{'авто' if w is None else w}: {reason}")
    rnd = db.get(Round, v.round_id)
    if rnd.status == "closed":
        from . import antifraud
        antifraud.run(db, rnd)      # вернуть автоматический вес, если правку сняли
        compute_day_results(db, rnd)
        if db.scalar(select(func.count()).select_from(Result).where(Result.scope == "week", Result.period_start == rnd.week_start)):
            compute_week_results(db, rnd.week_start)
    db.commit()
    return RedirectResponse("/admin/weight?msg=Сохранено,+итоги+пересчитаны", status_code=303)


@router.get("/log", response_class=HTMLResponse)
def admin_log(request: Request, a: Admin = Depends(current_admin), db: Session = Depends(get_db)):
    rows = db.scalars(select(AdminLog).order_by(AdminLog.id.desc()).limit(300)).all()
    return page(request, "admin/log.html", a=a, rows=rows)


def create_admin(login: str) -> tuple[str, str]:
    secret = base64.b32encode(secrets.token_bytes(20)).decode()
    with SessionLocal() as db:
        db.add(Admin(login=login, totp_secret=secret))
        db.commit()
    return secret, f"otpauth://totp/weeklyvox:{login}?secret={secret}&issuer=weeklyvox"


if __name__ == "__main__":
    if len(sys.argv) == 3 and sys.argv[1] == "create":
        sec, uri = create_admin(sys.argv[2])
        print("Секрет TOTP (покажется один раз, добавьте в приложение-аутентификатор):", sec, "\nURI:", uri, sep="\n")
    else:
        print("usage: python -m app.admin create <login>")
