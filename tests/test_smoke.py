from datetime import datetime, timezone

from fastapi.testclient import TestClient

from app.main import app
from app.weeks import week_bounds

c = TestClient(app)


def test_home_ru_and_en():
    assert "Голос народа" in c.get("/?lang=ru").text
    assert "Voice of the People" in c.get("/?lang=en").text


def test_health():
    assert c.get("/healthz").json()["ok"] is True


def test_week_bounds():
    s, e = week_bounds(datetime(2026, 12, 20, 15, tzinfo=timezone.utc))  # воскресенье
    assert (s.isoformat(), e.isoformat()) == ("2026-12-14T00:00:00+00:00", "2026-12-20T23:59:59+00:00")


def test_cloud_api_ok():
    r = c.get("/api/cloud")
    assert r.status_code == 200 and isinstance(r.json(), list)
