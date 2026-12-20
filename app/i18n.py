import json
from pathlib import Path

from fastapi import Request

from .config import settings

_DIR = Path(__file__).parent / "locales"
_STRINGS = {l: json.loads((_DIR / f"{l}.json").read_text("utf-8")) for l in settings.languages}


def pick_lang(request: Request) -> str:
    """?lang= -> cookie -> Accept-Language -> default."""
    cand = request.query_params.get("lang") or request.cookies.get("lang")
    if cand in _STRINGS:
        return cand
    for part in request.headers.get("accept-language", "").split(","):
        code = part.split(";")[0].strip()[:2].lower()
        if code in _STRINGS:
            return code
    return settings.default_lang


def translate(lang: str, key: str) -> str:
    return _STRINGS.get(lang, {}).get(key) or _STRINGS[settings.default_lang].get(key) or key
