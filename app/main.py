from datetime import datetime, timedelta, timezone
from pathlib import Path

from fastapi import Depends, FastAPI, Request
from sqlalchemy import func, select
from sqlalchemy.orm import Session
from fastapi.responses import HTMLResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates

from .config import settings
from .db import get_db
from .models import MentionHourly, Person
from .i18n import pick_lang, translate
from .weeks import week_bounds

BASE = Path(__file__).parent
app = FastAPI(title="weeklyvox", docs_url=None, redoc_url=None, openapi_url=None)
app.mount("/static", StaticFiles(directory=BASE / "static"), name="static")
templates = Jinja2Templates(directory=BASE / "templates")


def render(request: Request, name: str, **ctx) -> HTMLResponse:
    lang = pick_lang(request)
    ctx.update(request=request, lang=lang, languages=settings.languages,
               t=lambda k: translate(lang, k))
    resp = templates.TemplateResponse(request, name, ctx)
    resp.set_cookie("lang", lang, max_age=31536000, samesite="lax", httponly=True)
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
    _, end = week_bounds()
    return render(request, "index.html", week_end=end.isoformat(), cloud=news_cloud(db))


@app.get("/api/cloud")
def api_cloud(db: Session = Depends(get_db)):
    return JSONResponse(news_cloud(db), headers={"Cache-Control": "public, max-age=300"})


@app.get("/healthz")
def healthz():
    return JSONResponse({"ok": True, "time": datetime.now(timezone.utc).isoformat()})
