from datetime import date, datetime, timedelta, timezone
from pathlib import Path

from fastapi import Depends, FastAPI, HTTPException, Request
from sqlalchemy import func, select
from sqlalchemy.orm import Session
from fastapi.responses import HTMLResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates

from .config import settings
from .db import get_db
from .models import MentionHourly, Person
from .i18n import pick_lang, translate
from . import admin, api
from .models import FraudStat, Result, Round
from .comments import SORTS, comment_page, reactions_open
from .rounds import get_or_create_round
from .security import COOKIE, issue_token, read_token, token_from_request, token_hash
from .weeks import day_bounds, week_bounds

BASE = Path(__file__).parent
app = FastAPI(title="weeklyvox", docs_url=None, redoc_url=None, openapi_url=None)
app.include_router(api.router)
app.include_router(admin.router)
PHOTOS = Path(__file__).resolve().parents[1] / "var" / "photos"
if PHOTOS.exists():  # в проде раздаёт nginx
    app.mount("/photos", StaticFiles(directory=PHOTOS), name="photos")
app.mount("/static", StaticFiles(directory=BASE / "static"), name="static")
templates = Jinja2Templates(directory=BASE / "templates")


def render(request: Request, name: str, **ctx) -> HTMLResponse:
    lang = pick_lang(request)
    ctx.update(request=request, lang=lang, languages=settings.languages,
               t=lambda k: translate(lang, k))
    raw = request.cookies.get(COOKIE)
    if not read_token(raw):
        raw = issue_token()  # токен выдаём при первом заходе на любую страницу: его возраст считается от него (ТЗ 3.7 п.5)
    ctx["token"] = raw
    resp = templates.TemplateResponse(request, name, ctx)
    resp.set_cookie("lang", lang, max_age=31536000, samesite="lax", httponly=True)
    resp.set_cookie(COOKIE, raw, max_age=365 * 86400, samesite="lax", httponly=True)
    return resp


def news_cloud(db: Session, limit: int = 60) -> list[dict]:
    """Облако тегов: упоминания в новостях за последние 24 ч (никаких данных голосования)."""
    since = datetime.now(timezone.utc) - timedelta(hours=24)
    q = (select(Person.id, Person.display_name, func.sum(MentionHourly.count).label("n"))
         .join(Person, Person.id == MentionHourly.person_id)
         .where(MentionHourly.hour >= since, Person.status == "active")
         .group_by(Person.id).order_by(func.sum(MentionHourly.count).desc()).limit(limit))
    rows = db.execute(q).all()
    if not rows:
        return []
    top = rows[0].n
    # размер 0.9..3.2 rem, корневая шкала: иначе один лидер забивает всё
    return [{"id": r.id, "name": r.display_name, "n": int(r.n), "size": round(0.9 + 2.3 * (r.n / top) ** 0.5, 2)}
            for r in sorted(rows, key=lambda r: r.display_name)]


@app.get("/", response_class=HTMLResponse)
def home(request: Request, db: Session = Depends(get_db)):
    _, end = day_bounds()
    last = latest_period(db, "day")
    return render(request, "index.html", week_end=end.isoformat(), cloud=news_cloud(db),
                  last_day=last, last_res=top5(db, "day", last) if last else None)


@app.get("/api/cloud")
def api_cloud(db: Session = Depends(get_db)):
    return JSONResponse(news_cloud(db), headers={"Cache-Control": "public, max-age=300"})


@app.get("/healthz")
def healthz():
    return JSONResponse({"ok": True, "time": datetime.now(timezone.utc).isoformat()})


def top5(db: Session, scope: str, period: date) -> dict:
    """Пятёрка по каждой номинации. Только места — без чисел и процентов."""
    out = {}
    for kind in ("plus", "minus"):
        rows = db.execute(select(Result.rank, Person).join(Person, Person.id == Result.person_id)
                          .where(Result.scope == scope, Result.period_start == period, Result.kind == kind, Person.status == "active")
                          .order_by(Result.rank, Person.display_name)).all()
        shared = {r for r, _ in rows if sum(1 for x, _ in rows if x == r) > 1}
        out[kind] = [{"rank": r, "p": p, "shared": r in shared, "winner": r == 1} for r, p in rows]
    return out


def latest_period(db: Session, scope: str) -> date | None:
    return db.scalar(select(func.max(Result.period_start)).where(Result.scope == scope))


@app.get("/vote", response_class=HTMLResponse)
def vote_page(request: Request, db: Session = Depends(get_db)):
    _, end = day_bounds()
    return render(request, "vote.html", round_end=end.isoformat(), captcha=settings.captcha_enabled)


def _listing(request, db, scope, tpl):
    rows = db.scalars(select(Result.period_start).where(Result.scope == scope).distinct().order_by(Result.period_start.desc()).limit(60)).all()
    return render(request, tpl, periods=rows)


@app.get("/days", response_class=HTMLResponse)
def days(request: Request, db: Session = Depends(get_db)):
    return _listing(request, db, "day", "periods.html")


@app.get("/weeks", response_class=HTMLResponse)
def weeks(request: Request, db: Session = Depends(get_db)):
    return _listing(request, db, "week", "periods.html")


def _period(request, db, scope, iso):
    try:
        d = date.fromisoformat(iso)
    except ValueError:
        raise HTTPException(404)
    today = datetime.now(timezone.utc).date()
    # результаты только закрытых периодов: открытый период не раскрываем
    open_until = today if scope == "day" else week_bounds()[1].date()
    if d >= open_until if scope == "day" else d >= week_bounds()[0].date():
        raise HTTPException(404)
    res = top5(db, scope, d)
    end = d + timedelta(days=6) if scope == "week" else d
    ctx = {}
    if scope == "day":
        sort = request.query_params.get("sort", "best")
        sort = sort if sort in SORTS else "best"
        rnd = db.scalar(select(Round).where(Round.day == d))
        _, tok = token_from_request(request, None)
        mine = token_hash(tok) if tok else None
        if rnd is not None:
            def pg(name):
                v = request.query_params.get(name, "1")
                return int(v) if v.isdigit() else 1
            ctx = {"sort": sort, "can_react": reactions_open(rnd, datetime.now(timezone.utc)),
                   "comments": {k: comment_page(db, rnd, k, [x["p"].id for x in res[k]], sort, pg("p" + k[0]), mine)
                                for k in ("plus", "minus")}}
    return render(request, "period.html", scope=scope, period=d, period_end=end, res=res, **ctx)


@app.get("/about", response_class=HTMLResponse)
def about(request: Request):
    return render(request, "about.html", owner=settings)


@app.get("/terms", response_class=HTMLResponse)
def terms(request: Request):
    return render(request, "terms.html", owner=settings)


@app.get("/privacy", response_class=HTMLResponse)
def privacy(request: Request):
    return render(request, "privacy.html", owner=settings)


@app.get("/p/{pid}", response_class=HTMLResponse)
def person_card(pid: int, request: Request, db: Session = Depends(get_db)):
    p = db.get(Person, pid)
    if not p or p.status != "active":
        raise HTTPException(404)
    hist = db.execute(select(Result.scope, Result.period_start, Result.kind, Result.rank).where(Result.person_id == pid)
                      .order_by(Result.period_start.desc()).limit(60)).all()
    return render(request, "person.html", p=p, hist=hist)


@app.get("/days/{iso}", response_class=HTMLResponse)
def day_results(iso: str, request: Request, db: Session = Depends(get_db)):
    return _period(request, db, "day", iso)


@app.get("/weeks/{iso}", response_class=HTMLResponse)
def week_results(iso: str, request: Request, db: Session = Depends(get_db)):
    return _period(request, db, "week", iso)


INTEGRITY_FIELDS = ("attempts", "accepted", "rej_captcha", "rej_repeat", "rej_ip", "rej_other",
                    "votes_reduced", "reactions_reduced", "top5_changed_plus", "top5_changed_minus")


def integrity_rows(db: Session, days: int = 30) -> list[dict]:
    """Только агрегаты по закрытым суткам. Пороги и правила не раскрываются (ТЗ 3.8)."""
    rounds = db.scalars(select(Round).where(Round.status == "closed").order_by(Round.day.desc()).limit(days)).all()
    out = []
    for r in rounds:
        m = {k: 0 for k in INTEGRITY_FIELDS}
        m.update({k: int(v) for k, v in db.execute(select(FraudStat.metric, FraudStat.value).where(FraudStat.round_id == r.id)) if k in m})
        out.append({"day": r.day, "week_start": r.week_start, **m,
                    "rejected": m["rej_captcha"] + m["rej_repeat"] + m["rej_ip"] + m["rej_other"],
                    "top5_changed": bool(m["top5_changed_plus"] or m["top5_changed_minus"])})
    return out


@app.get("/integrity", response_class=HTMLResponse)
def integrity(request: Request, db: Session = Depends(get_db)):
    rows = integrity_rows(db)
    weeks = {}
    for r in rows:
        w = weeks.setdefault(r["week_start"], {"week_start": r["week_start"], "attempts": 0, "accepted": 0, "rejected": 0,
                                               "votes_reduced": 0, "reactions_reduced": 0, "top5_changed": False})
        for k in ("attempts", "accepted", "rejected", "votes_reduced", "reactions_reduced"):
            w[k] += r[k]
        w["top5_changed"] |= r["top5_changed"]
    mx = max([r["attempts"] for r in rows] + [1])
    return render(request, "integrity.html", rows=rows, weeks=sorted(weeks.values(), key=lambda w: w["week_start"], reverse=True), mx=mx)
