from datetime import datetime, timedelta, timezone


def week_bounds(now: datetime | None = None) -> tuple[datetime, datetime]:
    """Неделя: пн 00:00:00 UTC — вс 23:59:59 UTC (ТЗ 3.1)."""
    now = (now or datetime.now(timezone.utc)).astimezone(timezone.utc)
    start = (now - timedelta(days=now.weekday())).replace(hour=0, minute=0, second=0, microsecond=0)
    return start, start + timedelta(days=7) - timedelta(seconds=1)
