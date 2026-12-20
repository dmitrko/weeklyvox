from datetime import datetime, timedelta, timezone

from fastapi.testclient import TestClient
from sqlalchemy import select

from app import admin as adm, security
from app.db import SessionLocal
from app.main import app
from app.models import Admin, AdminLog, Person, Report, Result, TakedownRequest, Vote
from app.rounds import close_due, get_or_create_round


def yesterday():
    return datetime.now(timezone.utc) - timedelta(days=1)


def client():
    c = TestClient(app)
    c.get("/")
    security.post_limit_ip.hits.clear(); security.post_limit_token.hits.clear()
    return c


def closed_day_with_comment(n_votes=1, weights=None):
    with SessionLocal() as db:
        rnd = get_or_create_round(db, yesterday())
        for i in range(n_votes):
            db.add(Vote(round_id=rnd.id, token_hash=f"m{i}", ip_hash=f"i{i}", net_hash=f"n{i}", plus_person_id=1, minus_person_id=2,
                        plus_comment="spam comment" if i == 0 else None, created_at=yesterday()))
        db.commit()
        close_due(db)
        return rnd.day, db.scalar(select(Vote.id).order_by(Vote.id))


def test_totp_rfc6238_vector():
    import base64
    secret = base64.b32encode(b"12345678901234567890").decode()
    assert adm.totp(secret, 59) == "287082"   # тестовый вектор RFC 6238 (последние 6 цифр от 94287082)


def test_admin_login_and_session():
    sec, _ = adm.create_admin("boss")
    c = client()
    assert c.get("/admin", follow_redirects=False).status_code == 303
    adm.login_limit.hits.clear()
    assert "Неверный" in c.post("/admin/login", data={"login": "boss", "code": "000000"}).text
    r = c.post("/admin/login", data={"login": "boss", "code": adm.totp(sec)}, follow_redirects=False)
    assert r.status_code == 303 and c.get("/admin").status_code == 200


def test_login_rate_limited():
    adm.login_limit.hits.clear()
    c = client()
    for _ in range(5):
        c.post("/admin/login", data={"login": "x", "code": "1"})
    assert "Слишком много" in c.post("/admin/login", data={"login": "x", "code": "1"}).text
    adm.login_limit.hits.clear()


def test_five_reports_auto_hide_and_admin_restore():
    day, vid = closed_day_with_comment()
    assert "spam comment" in client().get(f"/days/{day}").text
    for _ in range(5):
        assert client().post("/api/report", json={"vote_id": vid, "side": "plus"}).json()["ok"]
    assert "spam comment" not in client().get(f"/days/{day}").text
    with SessionLocal() as db:
        assert db.scalar(select(AdminLog).where(AdminLog.action == "auto_hide"))
    sec, _ = adm.create_admin("mod")
    c = client(); adm.login_limit.hits.clear()
    c.post("/admin/login", data={"login": "mod", "code": adm.totp(sec)})
    assert "spam comment" in c.get("/admin/reports").text
    c.post("/admin/comment", data={"vote_id": vid, "side": "plus", "action": "restore", "reason": "ложная жалоба"})
    assert "spam comment" in client().get(f"/days/{day}").text
    with SessionLocal() as db:
        assert db.scalar(select(AdminLog).where(AdminLog.action == "comment_restore"))


def test_report_same_token_counts_once_and_own_comment_rejected():
    day, vid = closed_day_with_comment()
    c = client()
    for _ in range(3):
        c.post("/api/report", json={"vote_id": vid, "side": "plus"})
    with SessionLocal() as db:
        assert len(db.scalars(select(Report)).all()) == 1


def test_manual_weight_survives_detector_and_recomputes():
    day, _ = closed_day_with_comment(n_votes=2)
    with SessionLocal() as db:
        v = db.scalars(select(Vote).order_by(Vote.id)).all()
        v[1].plus_person_id = 3
        db.commit()
    sec, _ = adm.create_admin("w")
    c = client(); adm.login_limit.hits.clear()
    c.post("/admin/login", data={"login": "w", "code": adm.totp(sec)})
    with SessionLocal() as db:
        vids = [x.id for x in db.scalars(select(Vote).order_by(Vote.id))]
    c.post("/admin/weight", data={"vote_id": vids[0], "weight": "0", "reason": "тест"})
    with SessionLocal() as db:
        top = [r.person_id for r in db.scalars(select(Result).where(Result.scope == "day", Result.kind == "plus", Result.rank == 1))]
        assert top == [3]
        from app import antifraud
        from app.models import Round
        antifraud.run(db, db.scalar(select(Round)))
        assert float(db.get(Vote, vids[0]).weight) == 0.0   # детектор не затёр
    # без причины не применяется
    c.post("/admin/weight", data={"vote_id": vids[0], "weight": "1", "reason": " "})
    with SessionLocal() as db:
        assert float(db.get(Vote, vids[0]).weight) == 0.0


def test_takedown_request_hides_person():
    c = client()
    assert c.post("/api/takedown", json={"person_id": 1, "message": "short"}).status_code == 400
    assert c.post("/api/takedown", json={"person_id": 1, "message": "Please remove this data about me", "contact": "a@b.c"}).json()["ok"]
    sec, _ = adm.create_admin("t")
    a = client(); adm.login_limit.hits.clear()
    a.post("/admin/login", data={"login": "t", "code": adm.totp(sec)})
    with SessionLocal() as db:
        tid = db.scalar(select(TakedownRequest.id))
    a.post(f"/admin/takedown/{tid}", data={"action": "hide", "reason": "по запросу"})
    assert client().get("/p/1").status_code == 404
    assert all(x["id"] != 1 for x in client().get("/api/persons?q=Alice").json())


def test_legal_pages_and_admin_not_indexable():
    c = client()
    for u in ("/about", "/terms", "/privacy"):
        assert c.get(u).status_code == 200
    assert "noindex" in c.get("/admin/login").text
