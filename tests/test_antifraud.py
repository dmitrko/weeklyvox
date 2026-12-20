from datetime import datetime, timedelta, timezone

from fastapi.testclient import TestClient
from sqlalchemy import select

from app import security, stats
from app.db import SessionLocal
from app.main import app
from app.models import Reaction, Result, Round, Vote
from app.rounds import close_due, get_or_create_round


def yesterday():
    return datetime.now(timezone.utc) - timedelta(days=1)


def new_client():
    c = TestClient(app)
    c.get("/")  # токен выдаётся при первом заходе на любую страницу
    return c


def reset_limiters():
    security.post_limit_ip.hits.clear()
    security.post_limit_token.hits.clear()


def add_votes(db, rnd, n, plus, minus, net, prefix, comment=None, weight=1.0):
    for i in range(n):
        db.add(Vote(round_id=rnd.id, token_hash=f"{prefix}t{i}", ip_hash=f"{prefix}ip{i}", net_hash=net(i), plus_person_id=plus,
                    minus_person_id=minus, plus_comment=comment, base_weight=weight, weight=weight,
                    created_at=yesterday() - timedelta(minutes=i * 7)))


def test_token_issued_on_any_page():
    c = TestClient(app)
    assert "vt" in c.get("/").cookies or "vt" in c.cookies


def test_attack_200_attempts_from_one_ip_is_counted():
    reset_limiters()
    codes = []
    for _ in range(200):
        codes.append(new_client().post("/api/vote", json={"plus_id": 1, "minus_id": 2}).status_code)
    assert codes.count(200) <= 3          # лимит IP
    with SessionLocal() as db:
        s = stats.for_round(db, get_or_create_round(db).id)
    assert s["attempts"] == 200 and s["accepted"] == codes.count(200)
    assert s["rej_ip"] >= 150             # остальные отклонены лимитами (ip_limit/rate)
    reset_limiters()


def test_detector_catches_shared_network_and_duplicate_comments_and_reports_impact():
    with SessionLocal() as db:
        rnd = get_or_create_round(db, yesterday())
        add_votes(db, rnd, 100, 1, 2, lambda i: "BOTNET", "b")                 # 100 токенов из одной подсети, все «A против B»
        add_votes(db, rnd, 30, 3, 4, lambda i: f"net{i}", "h")                  # 30 живых голосов за персону 3 из разных сетей
        add_votes(db, rnd, 5, 5, 6, lambda i: f"dn{i}", "d", comment="Buy cheap stuff at my page!!!")  # одинаковые комментарии
        db.commit()
        out = close_due(db)
        assert out["closed"] == 1
        day = rnd.day
        s = stats.for_round(db, rnd.id)
        ws = {v.token_hash: float(v.weight) for v in db.scalars(select(Vote).where(Vote.round_id == rnd.id))}
        top_plus = db.scalars(select(Result.person_id).where(Result.scope == "day", Result.period_start == day, Result.kind == "plus", Result.rank == 1)).all()
    assert all(ws[f"bt{i}"] == 0.2 for i in range(100))          # накрутка с одной подсети занижена
    assert all(ws[f"ht{i}"] == 1.0 for i in range(30))           # честные не задеты
    assert all(ws[f"dt{i}"] == 0.2 for i in range(5))            # одинаковые комментарии
    assert s["votes_reduced"] == 105 and s["net_bursts"] == 1 and s["dup_comment_groups"] == 1
    assert top_plus == [3]                                       # без антифрода победила бы накрутка (100 > 30)
    assert s["top5_changed_plus"] == 1                           # и это отражено в статистике


def test_detector_is_idempotent_and_keeps_young_token_weight():
    from app import antifraud
    with SessionLocal() as db:
        rnd = get_or_create_round(db, yesterday())
        add_votes(db, rnd, 3, 1, 2, lambda i: f"n{i}", "y", weight=0.5)
        db.commit()
        antifraud.run(db, rnd); antifraud.run(db, rnd)
        assert {float(v.weight) for v in db.scalars(select(Vote).where(Vote.round_id == rnd.id))} == {0.5}


def _closed_vote(db):
    rnd = get_or_create_round(db, yesterday())
    v = Vote(round_id=rnd.id, token_hash="author", ip_hash="ia", net_hash="na", plus_person_id=1, minus_person_id=2,
             plus_comment="good one", minus_comment=None, created_at=yesterday())
    db.add(v); db.commit()
    return rnd, v


def test_reactions_rules_and_log():
    reset_limiters()
    with SessionLocal() as db:
        rnd, v = _closed_vote(db)
        vid = v.id
        r_open = rnd.status
    c = new_client()
    assert r_open == "open"
    assert c.post("/api/reactions", json={"vote_id": vid, "side": "plus", "value": 1}).json()["error"] == "closed"  # раунд ещё открыт
    with SessionLocal() as db:
        db.get(Round, 1).status = "closed"; db.commit()
    assert c.post("/api/reactions", json={"vote_id": vid, "side": "minus", "value": 1}).status_code == 404   # нет комментария
    assert c.post("/api/reactions", json={"vote_id": vid, "side": "plus", "value": 1}).json() == {"ok": True}
    assert c.post("/api/reactions", json={"vote_id": vid, "side": "plus", "value": -1}).json() == {"ok": True}  # смена
    with SessionLocal() as db:
        rs = list(db.scalars(select(Reaction)))
        assert len(rs) == 1 and rs[0].value == -1 and rs[0].token_hash and rs[0].ip_hash and rs[0].weight is not None  # лог для антифрода
    assert c.post("/api/reactions", json={"vote_id": vid, "side": "plus", "value": 0}).json() == {"ok": True}      # снятие
    with SessionLocal() as db:
        assert db.scalar(select(Reaction.id)) is None
    reset_limiters()


def test_reactions_window_7_days_and_own_comment():
    reset_limiters()
    with SessionLocal() as db:
        rnd, v = _closed_vote(db)
        rnd.status = "closed"
        rnd.end_at = datetime.now(timezone.utc) - timedelta(days=8)  # окно закрылось
        db.commit(); vid = v.id
    assert new_client().post("/api/reactions", json={"vote_id": vid, "side": "plus", "value": 1}).json()["error"] == "closed"
    # автор не может лайкать себя
    with SessionLocal() as db:
        db.get(Round, 1).end_at = datetime.now(timezone.utc) - timedelta(hours=1)
        c = new_client()
        tok = security.read_token(c.cookies.get("vt"))
        db.get(Vote, vid).token_hash = security.token_hash(tok); db.commit()
    assert c.post("/api/reactions", json={"vote_id": vid, "side": "plus", "value": 1}).json()["error"] == "own_comment"
    reset_limiters()


def test_reaction_burst_gets_zero_weight():
    from app import antifraud
    now = datetime.now(timezone.utc)
    with SessionLocal() as db:
        rnd = get_or_create_round(db, now)
        for i in range(20):
            db.add(Reaction(vote_id=i + 1, side="plus", token_hash="spammer", ip_hash="ipx", value=1, base_weight=1, weight=1,
                            created_at=now - timedelta(seconds=i)))
        db.commit()
        assert antifraud.detect_reactions(db, rnd) >= 15
        db.commit()
        assert float(db.scalars(select(Reaction.weight)).first()) == 0.0


def test_integrity_page_shows_only_aggregates():
    with SessionLocal() as db:
        rnd = get_or_create_round(db, yesterday())
        add_votes(db, rnd, 3, 1, 2, lambda i: f"n{i}", "x")
        stats.incr(db, rnd.id, "attempts", 10); stats.incr(db, rnd.id, "accepted", 3); stats.incr(db, rnd.id, "rej_captcha", 7)
        db.commit(); close_due(db)
    html = TestClient(app).get("/integrity?lang=en").text
    assert "Voting integrity" in html and ">10<" in html and ">7<" in html
    low = html.lower()
    for secret in ("threshold:", "botnet", "token_hash", "ip_hash", "net_hash", "0.2"):
        assert secret not in low


def test_purge_ip_hashes_after_60_days():
    from app.rounds import purge_ip_hashes
    old, fresh = datetime.now(timezone.utc) - timedelta(days=61), datetime.now(timezone.utc) - timedelta(days=10)
    with SessionLocal() as db:
        rnd = get_or_create_round(db)
        for i, ts in enumerate((old, fresh)):
            db.add(Vote(round_id=rnd.id, token_hash=f"p{i}", ip_hash="secret", net_hash="n", plus_person_id=1, minus_person_id=2, created_at=ts))
        db.commit()
        assert purge_ip_hashes(db)["votes"] == 1
        got = {v.token_hash: (v.ip_hash, v.net_hash) for v in db.scalars(select(Vote))}
    assert got["p0"] == ("", None) and got["p1"] == ("secret", "n")


def test_comments_sorting_reactions_and_person_card():
    from app.comments import wilson
    assert wilson(10, 0) > wilson(1, 0) > wilson(0, 5) == 0.0 or wilson(0, 5) < wilson(1, 0)
    with SessionLocal() as db:
        rnd = get_or_create_round(db, yesterday())
        for i, txt in enumerate(["first", "second", "third"]):
            db.add(Vote(round_id=rnd.id, token_hash=f"c{i}", ip_hash=f"ci{i}", net_hash=f"cn{i}", plus_person_id=1, minus_person_id=2,
                        plus_comment=txt, created_at=yesterday() + timedelta(minutes=i)))
        db.commit()
        vids = [v.id for v in db.scalars(select(Vote).order_by(Vote.id))]
        for k in range(5):   # «second» — очень популярный, «first» — спорный
            db.add(Reaction(vote_id=vids[1], side="plus", token_hash=f"r{k}", ip_hash="x", value=1))
        db.add(Reaction(vote_id=vids[0], side="plus", token_hash="rr1", ip_hash="x", value=1))
        db.add(Reaction(vote_id=vids[0], side="plus", token_hash="rr2", ip_hash="x", value=-1))
        db.commit()
        close_due(db)
        day = rnd.day
    c = new_client()
    html = c.get(f"/days/{day}").text
    assert html.index("second") < html.index("first") < html.index("third")          # лучшие
    assert c.get(f"/days/{day}?sort=new").text.index("third") < c.get(f"/days/{day}?sort=new").text.index("first")
    assert c.get(f"/days/{day}?sort=hot").text.index("first") < c.get(f"/days/{day}?sort=hot").text.index("third")
    r = c.post("/api/reactions", json={"vote_id": vids[2], "side": "plus", "value": 1})
    assert r.status_code == 200 and r.json()["ok"]
    assert 'class="rx on"' in c.get(f"/days/{day}").text
    p = c.get("/p/1")
    assert p.status_code == 200 and "Alice Alpha" in p.text and c.get("/p/999").status_code == 404
