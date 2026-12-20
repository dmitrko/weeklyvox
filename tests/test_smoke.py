from datetime import datetime, timezone

from fastapi.testclient import TestClient

from app.main import app
from app.weeks import day_bounds

c = TestClient(app)


def test_home_ru_and_en():
    assert "Голос народа" in c.get("/?lang=ru").text
    assert "Voice of the People" in c.get("/?lang=en").text


def test_health():
    assert c.get("/healthz").json()["ok"] is True


def test_day_bounds():
    s, e = day_bounds(datetime(2026, 12, 20, 15, tzinfo=timezone.utc))  # воскресенье
    assert (s.isoformat(), e.isoformat()) == ("2026-12-20T00:00:00+00:00", "2026-12-20T23:59:59+00:00")


def test_cloud_api_ok():
    r = c.get("/api/cloud")
    assert r.status_code == 200 and isinstance(r.json(), list)


def test_week_starts_sunday():
    from app.weeks import week_bounds
    for day in (20, 23, 26):  # вс 20.12, ср 23.12, сб 26.12
        s, e = week_bounds(datetime(2026, 12, day, 15, tzinfo=timezone.utc))
        assert (s.isoformat(), e.isoformat()) == ("2026-12-20T00:00:00+00:00", "2026-12-26T23:59:59+00:00")
    assert week_bounds(datetime(2026, 12, 27, 0, 0, 1, tzinfo=timezone.utc))[0].day == 27
