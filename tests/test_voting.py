import base64, hashlib, json
from datetime import datetime, timedelta, timezone

from fastapi.testclient import TestClient
from sqlalchemy import select

from app import security
from app.db import SessionLocal
from app.main import app
from app.models import Result, Round, Vote
from app.rounds import close_due, get_or_create_round


def new_client():
    c = TestClient(app)
    c.get("/vote")  # выдаёт токен-cookie
    return c


def vote(c, plus=1, minus=2, **kw):
    return c.post("/api/vote", json={"plus_id": plus, "minus_id": minus, **kw})


def test_vote_ok_and_once_per_day():
    c = new_client()
    assert vote(c).json() == {"ok": True}
    r = vote(c, 3, 4)
    assert r.status_code == 409 and r.json()["error"] == "already_voted"


def test_same_person_and_comment_rules():
    c = new_client()
    assert vote(c, 1, 1).json()["error"] == "same_person"
    assert vote(c, 1, 2, plus_comment="see http://spam.com").json()["error"] == "comment_contact"
    assert vote(c, 1, 2, minus_comment="x" * 281).json()["error"] == "comment_too_long"
    assert vote(c, 1, 999).json()["error"] == "unknown_person"
    assert vote(c, 1, 2, plus_comment="  ok  ").json()["ok"]


def test_no_token_rejected():
    assert TestClient(app).post("/api/vote", json={"plus_id": 1, "minus_id": 2}).json()["error"] == "no_token"


def test_ip_limit_three_per_day():
    codes = []
    for _ in range(4):
        codes.append(vote(new_client(), 1, 2).status_code)
    assert codes == [200, 200, 200, 429]


def test_cross_origin_blocked():
    c = new_client()
    r = c.post("/api/vote", json={"plus_id": 1, "minus_id": 2}, headers={"origin": "https://evil.example"})
    assert r.status_code == 403


def test_young_token_weight(monkeypatch):
    from app.config import settings
    monkeypatch.setattr(settings, "young_token_seconds", 3600)
    c = new_client()
    vote(c)
    with SessionLocal() as db:
        assert float(db.scalar(select(Vote.weight))) == 0.5


def test_open_day_exposes_no_counters_or_results():
    c = new_client()
    vote(c)
    today = datetime.now(timezone.utc).date().isoformat()
    assert c.get(f"/days/{today}").status_code == 404
    for url in ("/", "/days", "/weeks", "/api/cloud", "/api/persons?q=ali"):
        body = c.get(url).text.lower()
        assert "weighted" not in body and "share" not in body and "votes" not in body


def test_search_translit_and_prefix():
    c = TestClient(app)
    assert [p["name"] for p in c.get("/api/persons?q=ali").json()] == ["Alice Alpha"]
    assert c.get("/api/persons?q=Дмитр").json()[0]["name"] == "Dmitry Delta"  # транслитерация
    assert c.get("/api/persons?q=a").json() == []


def test_close_day_top5_ties_and_week():
    yesterday = datetime.now(timezone.utc) - timedelta(days=1)
    with SessionLocal() as db:
        rnd = get_or_create_round(db, yesterday)
        # плюс: персона 1 — 3 голоса; 2 и 3 — по одному (ничья 2-го места); минус: 4 — 2 голоса
        spec = [(1, 4), (1, 4), (1, 5), (2, 6), (3, 7)]
        for i, (pl, mi) in enumerate(spec):
            db.add(Vote(round_id=rnd.id, token_hash=f"t{i}", ip_hash=f"i{i}", plus_person_id=pl, minus_person_id=mi, weight=1))
        db.add(Vote(round_id=rnd.id, token_hash="bad", ip_hash="ib", plus_person_id=7, minus_person_id=6, base_weight=0, weight=0))  # вес 0 не считается
        db.commit()
        day = rnd.day
        out = close_due(db)
        assert out["closed"] == 1
        rows = db.execute(select(Result.kind, Result.person_id, Result.rank).where(Result.scope == "day", Result.period_start == day)
                          .order_by(Result.kind, Result.rank, Result.person_id)).all()
    plus = [(p, r) for k, p, r in rows if k == "plus"]
    assert plus == [(1, 1), (2, 2), (3, 2)]
    minus = [(p, r) for k, p, r in rows if k == "minus"]
    assert minus[0] == (4, 1)
    # закрытый день виден, без чисел
    c = TestClient(app)
    html = c.get(f"/days/{day}").text
    assert "Alice Alpha" in html and "weighted" not in html.lower()


def test_week_sums_weighted_votes_not_daily_wins():
    from app.rounds import compute_week_results
    from app.weeks import week_bounds
    with SessionLocal() as db:
        ws = week_bounds()[0].date()
        for d in range(3):
            r = Round(day=ws + timedelta(days=d), week_start=ws, start_at=datetime.now(timezone.utc), end_at=datetime.now(timezone.utc), status="closed")
            db.add(r); db.flush()
            # персона 1 выигрывает 2 дня по 1 голосу; персона 2 — 1 день, но 5 голосов
            n = 5 if d == 2 else 1
            pid = 2 if d == 2 else 1
            for k in range(n):
                db.add(Vote(round_id=r.id, token_hash=f"{d}-{k}", ip_hash="x", plus_person_id=pid, minus_person_id=7, weight=1))
        db.commit()
        compute_week_results(db, ws); db.commit()
        top = db.execute(select(Result.person_id, Result.rank).where(Result.scope == "week", Result.kind == "plus").order_by(Result.rank)).all()
    assert top[0] == (2, 1)  # 5 голосов > 2 голоса: считаем сумму, а не дневные победы


def test_altcha_roundtrip(monkeypatch):
    from app.config import settings
    monkeypatch.setattr(settings, "captcha_enabled", True)
    ch = security.altcha_challenge()
    n = next(i for i in range(ch["maxnumber"] + 1) if hashlib.sha256((ch["salt"] + str(i)).encode()).hexdigest() == ch["challenge"])
    payload = base64.b64encode(json.dumps({**{k: ch[k] for k in ("algorithm", "challenge", "salt", "signature")}, "number": n}).encode()).decode()
    assert security.altcha_verify(payload) is True
    assert security.altcha_verify(payload) is False  # повтор того же решения запрещён
    assert security.altcha_verify("garbage") is False


def test_one_sided_votes_and_completing_other_side():
    from app.models import Vote
    from sqlalchemy import select
    from app.db import SessionLocal
    c = TestClient(app); c.get("/")
    security.post_limit_ip.hits.clear(); security.post_limit_token.hits.clear()
    assert c.post("/api/vote", json={"plus_id": 1, "plus_comment": "good"}).json()["ok"]
    assert c.post("/api/vote", json={"plus_id": 2}).status_code == 409          # «за» уже подано
    assert c.post("/api/vote", json={"minus_id": 1}).json()["error"] == "same_person"
    assert c.post("/api/vote", json={"minus_id": 3, "minus_comment": "bad"}).json()["ok"]  # дозаполнение «против»
    with SessionLocal() as db:
        vs = db.scalars(select(Vote)).all()
        assert len(vs) == 1 and (vs[0].plus_person_id, vs[0].minus_person_id) == (1, 3) and vs[0].minus_comment == "bad"
    d = TestClient(app); d.get("/")
    assert d.post("/api/vote", json={"minus_id": 2}).json()["ok"]                # голос только «против»
