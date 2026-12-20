from datetime import datetime, timedelta, timezone


def day_bounds(now: datetime | None = None) -> tuple[datetime, datetime]:
    """Раунд голосования = сутки UTC: 00:00:00 — 23:59:59 (закрытие в полночь по Гринвичу)."""
    now = (now or datetime.now(timezone.utc)).astimezone(timezone.utc)
    start = now.replace(hour=0, minute=0, second=0, microsecond=0)
    return start, start + timedelta(days=1) - timedelta(seconds=1)
