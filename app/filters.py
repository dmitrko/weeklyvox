"""Автофильтр комментариев (ТЗ 3.5): ссылки, e-mail, телефоны, запрещённые слова."""
import re
from pathlib import Path

_URL = re.compile(r"(https?://|www\.|\b[\w-]+\.(com|net|org|ru|io|me|info|biz|xyz|ly|to)\b)", re.I)
_EMAIL = re.compile(r"[\w.+-]+@[\w-]+\.[\w.]+")
_PHONE = re.compile(r"(?:\+?\d[\s().-]*){7,}")
_BANNED_FILE = Path(__file__).parent / "banned_words.txt"


def _banned() -> list[str]:
    if not _BANNED_FILE.exists():
        return []
    return [w.strip().lower() for w in _BANNED_FILE.read_text("utf-8").splitlines() if w.strip() and not w.startswith("#")]


def clean_comment(text: str | None) -> tuple[str | None, str | None]:
    """-> (текст или None, код ошибки или None)."""
    if text is None:
        return None, None
    t = " ".join(text.split())
    if not t:
        return None, None
    if len(t) > 280:
        return None, "comment_too_long"
    if _URL.search(t) or _EMAIL.search(t) or _PHONE.search(t):
        return None, "comment_contact"
    low = t.lower()
    if any(w in low for w in _banned()):
        return None, "comment_banned"
    return t, None
