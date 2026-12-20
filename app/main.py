from datetime import datetime, timezone
from pathlib import Path

from fastapi import FastAPI, Request
from fastapi.responses import HTMLResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates

from .config import settings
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


@app.get("/", response_class=HTMLResponse)
def home(request: Request):
    _, end = week_bounds()
    return render(request, "index.html", week_end=end.isoformat())


@app.get("/healthz")
def healthz():
    return JSONResponse({"ok": True, "time": datetime.now(timezone.utc).isoformat()})
