"""Каталог персонажей (ТЗ, раздел 4).

Источник внимания: Wikimedia Pageviews API (запасной вариант из ТЗ; GDELT DOC API ограничен
1 запросом в 5 с, GKG весит сотни МБ в сутки — оставлен для тепловой карты v1.1).
Шаги кэшируются в var/catalog/, повторный запуск быстрый.

  python -m tools.catalog.build_catalog --n 500 --days 90 --projects en,ru,de
Этапы: views -> resolve -> photos -> load (можно --steps views,resolve).
"""
import argparse, csv, io, json, re, sys, time
from collections import defaultdict
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

import httpx
from PIL import Image

ROOT = Path(__file__).resolve().parents[2]
VAR = ROOT / "var" / "catalog"
PHOTOS = ROOT / "var" / "photos"
UA = "weeklyvox-catalog/0.1 (https://github.com/dmitrko/weeklyvox)"
client = httpx.Client(headers={"User-Agent": UA}, timeout=60, follow_redirects=True)

FREE_LICENSE = re.compile(r"^(cc0|cc[- ]by|cc[- ]by[- ]sa|pd|public domain|attribution|gfdl|fal|copyrighted free use)", re.I)


def get(url, **params):
    for attempt in range(5):
        r = client.get(url, params=params)
        if r.status_code == 200:
            return r.json()
        if r.status_code in (404,):
            return None
        time.sleep(2 ** attempt)
    r.raise_for_status()


def post(url, data):
    for attempt in range(5):
        r = client.post(url, data=data)
        if r.status_code == 200:
            return r.json()
        time.sleep(2 ** attempt)
    r.raise_for_status()


# ---------- 1. просмотры ----------
def step_views(days, projects):
    VAR.mkdir(parents=True, exist_ok=True)
    out = VAR / "views.json"
    data = json.loads(out.read_text("utf-8")) if out.exists() else {}  # {project: {title: {iso_date: views}}}
    today = date.today()
    for p in projects:
        per = data.setdefault(p, {})
        for i in range(2, days + 2):  # последние 1-2 дня API может ещё не отдавать
            d = today - timedelta(days=i)
            key = d.isoformat()
            if any(key in v for v in per.values()) and (VAR / f"done_{p}_{key}").exists():
                continue
            j = get(f"https://wikimedia.org/api/rest_v1/metrics/pageviews/top/{p}.wikipedia/all-access/{d:%Y/%m/%d}")
            if j:
                for a in j["items"][0]["articles"]:
                    t = a["article"]
                    if ":" in t or t == "Main_Page" or t.startswith(("-", ".")):
                        continue
                    per.setdefault(t, {})[key] = a["views"]
            (VAR / f"done_{p}_{key}").touch()
        print(f"views {p}: {len(per)} статей", file=sys.stderr)
    out.write_text(json.dumps(data), "utf-8")


# ---------- 2. Wikidata ----------
def parse_time(snak):
    try:
        v = snak["mainsnak"]["datavalue"]["value"]
        y, m, d = re.match(r"([+-]\d+)-(\d\d)-(\d\d)", v["time"]).groups()
        return int(y), int(m) or 1, int(d) or 1, v.get("precision", 11)
    except Exception:
        return None


def is_adult(born, today=None):
    today = today or date.today()
    y, m, d, prec = born
    if prec < 9:
        return False
    if prec == 9:  # только год: берём 31 декабря, т.е. возраст не завышаем
        m, d = 12, 31
    try:
        return today >= date(y + 18, m, d)
    except ValueError:
        return today >= date(y + 18, 3, 1)


def claim_ids(claims, prop):
    out = []
    for c in claims.get(prop, []):
        try:
            out.append(c["mainsnak"]["datavalue"]["value"]["id"])
        except Exception:
            pass
    return out


def step_resolve(top_candidates):
    """candidates: [(project, title, total_views)]. Возвращает {qid: info}."""
    cache_f = VAR / "wikidata.json"
    cache = json.loads(cache_f.read_text("utf-8")) if cache_f.exists() else {}
    by_proj = defaultdict(list)
    for p, t in top_candidates:
        if f"{p}|{t}" not in cache:
            by_proj[p].append(t)
    for p, titles in by_proj.items():
        for i in range(0, len(titles), 50):
            chunk = titles[i:i + 50]
            j = post("https://www.wikidata.org/w/api.php", {
                "action": "wbgetentities", "format": "json", "sites": f"{p}wiki",
                "titles": "|".join(t.replace("_", " ") for t in chunk),
                "props": "claims|sitelinks|labels|descriptions|aliases",
                "languages": "en|ru|de", "sitefilter": "enwiki|ruwiki|dewiki|nlwiki"})
            ents = {}
            for e in (j or {}).get("entities", {}).values():
                if "claims" not in e:
                    continue
                sl = e.get("sitelinks", {}).get(f"{p}wiki", {}).get("title")
                if sl:
                    ents[sl.replace(" ", "_")] = e
            for t in chunk:
                e = ents.get(t) or ents.get(t.replace("_", " "))
                cache[f"{p}|{t}"] = slim_entity(e) if e else None
            print(f"wikidata {p}: {i + len(chunk)}/{len(titles)}", file=sys.stderr)
            cache_f.write_text(json.dumps(cache), "utf-8")
    return cache


def slim_entity(e):
    c = e["claims"]
    if "Q5" not in claim_ids(c, "P31"):
        return {"human": False}
    born = parse_time((c.get("P569") or [None])[0]) if c.get("P569") else None
    img = None
    for s in c.get("P18", []):
        try:
            img = s["mainsnak"]["datavalue"]["value"]; break
        except Exception:
            pass
    sl = e.get("sitelinks", {})
    return {
        "human": True, "qid": e["id"], "nsites": len(e.get("sitelinks_all", sl)), "dead": bool(c.get("P570")), "born": born, "image": img,
        "country": claim_ids(c, "P27")[:1], "occupation": claim_ids(c, "P106")[:2],
        "given": claim_ids(c, "P735")[:1], "family": claim_ids(c, "P734")[:1],
        "labels": {k: v["value"] for k, v in e.get("labels", {}).items()},
        "desc": {k: v["value"] for k, v in e.get("descriptions", {}).items()},
        "aliases": {k: [a["value"] for a in v] for k, v in e.get("aliases", {}).items()},
        "wiki": {k[:-4]: v["title"] for k, v in sl.items()},
    }


def fetch_labels(qids):
    cache_f = VAR / "labels.json"
    cache = json.loads(cache_f.read_text("utf-8")) if cache_f.exists() else {}
    need = sorted(q for q in set(qids) if q not in cache)
    for i in range(0, len(need), 50):
        j = post("https://www.wikidata.org/w/api.php", {
            "action": "wbgetentities", "format": "json", "ids": "|".join(need[i:i + 50]),
            "props": "labels", "languages": "en|ru"})
        for q, e in (j or {}).get("entities", {}).items():
            cache[q] = {k: v["value"] for k, v in e.get("labels", {}).items()}
    cache_f.write_text(json.dumps(cache), "utf-8")
    return cache


def pick(d, *langs):
    for l in langs:
        if d.get(l):
            return d[l]
    return next(iter(d.values()), "")


# ---------- 3. отбор ----------
def select(views, n, cache, windows_end):
    """Агрегируем просмотры по qid и применяем фильтры ТЗ п.4.3."""
    agg = {}
    for p, arts in views.items():
        for t, byday in arts.items():
            info = cache.get(f"{p}|{t}")
            if not info or not info["human"]:
                continue
            a = agg.setdefault(info["qid"], {"info": info, "days": defaultdict(int), "stats": defaultdict(int)})
            for d, v in byday.items():
                a["days"][d] += v
    rows = []
    for qid, a in agg.items():
        i = a["info"]
        if i["dead"] or not i["born"] or not is_adult(i["born"]) or not i["image"] or not i["wiki"]:
            continue
        v = {k: sum(x for d, x in a["days"].items() if (windows_end - date.fromisoformat(d)).days < k) for k in (7, 30, 90)}
        rows.append((qid, i, v))
    rows.sort(key=lambda r: -r[2][90])
    return rows[:n]


# ---------- 3b. упоминания в новостях (GDELT DOC API) ----------
GDELT = "https://api.gdeltproject.org/api/v2/doc/doc"


def news_query_name(info):
    name = info["labels"].get("en", "")
    return name if name and name.isascii() and len(name) > 3 else None


def step_news(rows, timespan="90d"):
    """{qid: {YYYY-MM-DD: статей}}. 1 запрос на человека, не чаще раза в 5.5 с; кэш — можно прерывать."""
    f = VAR / "news.json"
    cache = json.loads(f.read_text("utf-8")) if f.exists() else {}
    todo = [(q, i) for q, i, _ in rows if q not in cache]
    last = 0.0
    for k, (qid, info) in enumerate(todo, 1):
        name = news_query_name(info)
        if not name:
            cache[qid] = None
            continue
        q = f'"{name}" sourcelang:english'
        for attempt in range(6):
            time.sleep(max(0.0, 5.5 - (time.time() - last)))
            last = time.time()
            try:
                r = client.get(GDELT, params={"query": q, "mode": "timelinevolraw", "timespan": timespan, "format": "json"})
                j = r.json() if r.status_code == 200 and r.text.lstrip().startswith("{") else None
            except Exception:
                j = None
            if j is not None:
                break
            time.sleep(10 * (attempt + 1))
        else:
            print(f"news: пропуск {name}", file=sys.stderr); continue
        series = (j.get("timeline") or [{}])[0].get("data", [])
        cache[qid] = {f"{d['date'][:4]}-{d['date'][4:6]}-{d['date'][6:8]}": d["value"] for d in series}
        if k % 20 == 0:
            f.write_text(json.dumps(cache), "utf-8")
            print(f"news {k}/{len(todo)}", file=sys.stderr)
    f.write_text(json.dumps(cache), "utf-8")
    return cache


def news_windows(series, end):
    return {k: int(sum(v for d, v in (series or {}).items() if 0 <= (end - date.fromisoformat(d)).days < k)) for k in (7, 30, 90)}


# ---------- 3c. от новостей к людям: GDELT GKG (BigQuery) -> Wikidata ----------
def step_gkg(csv_path, top_names, n):
    """CSV name,d,n (tools/catalog/sql/gkg_persons_90d.sql) -> строки (qid, info, окна) по убыванию упоминаний."""
    tot, daily_by_name, last = defaultdict(int), defaultdict(dict), date.min
    with open(csv_path, encoding="utf-8") as f:
        for r in csv.DictReader(f):
            c = int(r["n"]); tot[r["name"]] += c
            daily_by_name[r["name"]][r["d"]] = c
            last = max(last, date.fromisoformat(r["d"]))
    names = [x for x, _ in sorted(tot.items(), key=lambda kv: -kv[1])[:top_names]]
    f_cache = VAR / "gkg_map.json"
    cache = json.loads(f_cache.read_text("utf-8")) if f_cache.exists() else {}  # name -> slim entity | None
    todo = [x for x in names if x not in cache]
    for k, name in enumerate(todo, 1):
        j = get("https://www.wikidata.org/w/api.php", action="wbsearchentities", search=name, language="en",
                uselang="en", type="item", limit=7, format="json")
        ids = [h["id"] for h in (j or {}).get("search", [])]
        best = None
        if ids:
            e_j = post("https://www.wikidata.org/w/api.php", {
                "action": "wbgetentities", "format": "json", "ids": "|".join(ids),
                "props": "claims|sitelinks|labels|descriptions|aliases", "languages": "en|ru|de"})
            for e in (e_j or {}).get("entities", {}).values():
                if "claims" not in e:
                    continue
                e["sitelinks_all"] = e.get("sitelinks", {})
                e["sitelinks"] = {k2: v for k2, v in e["sitelinks"].items() if k2 in ("enwiki", "ruwiki", "dewiki", "nlwiki")}
                si = slim_entity(e)
                if si.get("human") and (best is None or si["nsites"] > best["nsites"]):
                    best = si  # при тёзках берём самого "известного" (больше языковых статей)
        cache[name] = best
        if k % 100 == 0:
            f_cache.write_text(json.dumps(cache), "utf-8"); print(f"gkg->wikidata {k}/{len(todo)}", file=sys.stderr)
        time.sleep(0.1)
    f_cache.write_text(json.dumps(cache), "utf-8")
    # один человек может прийти под несколькими написаниями — складываем по дням
    per_q, info_q = defaultdict(lambda: defaultdict(int)), {}
    for name in names:
        i = cache.get(name)
        if not i or i["dead"] or not i["born"] or not is_adult(i["born"]) or not i["image"] or not i["wiki"]:
            continue
        info_q[i["qid"]] = i
        for d, c in daily_by_name[name].items():
            per_q[i["qid"]][d] += c
    end = last + timedelta(days=1)
    rows = [(q, info_q[q], news_windows(per_q[q], end)) for q in per_q]
    rows.sort(key=lambda r: -r[2][90])
    return rows[:n], {q: dict(v) for q, v in per_q.items()}


# ---------- 4. фото ----------
def commons_meta(files):
    out = {}
    for i in range(0, len(files), 50):
        chunk = files[i:i + 50]
        j = post("https://commons.wikimedia.org/w/api.php", {
            "action": "query", "format": "json", "prop": "imageinfo", "iiprop": "extmetadata",
            "titles": "|".join("File:" + f for f in chunk), "redirects": 1})
        q = (j or {}).get("query", {})
        redir = {r["to"]: r["from"] for r in q.get("redirects", [])}
        for pg in q.get("pages", {}).values():
            ii = pg.get("imageinfo")
            if not ii:
                continue
            m = ii[0]["extmetadata"]
            title = pg["title"][5:]
            lic = m.get("LicenseShortName", {}).get("value", "")
            author = re.sub(r"<[^>]+>", "", m.get("Artist", {}).get("value", "")).strip()
            rec = {"license": lic, "author": author[:300], "free": bool(FREE_LICENSE.match(lic))}
            out[title.replace(" ", "_")] = rec
            if title in redir:
                out[redir[title].replace("File:", "").replace(" ", "_")] = rec
    return out


def download_photo(qid, fname):
    PHOTOS.mkdir(parents=True, exist_ok=True)
    ok = True
    for w in (200, 600):
        dst = PHOTOS / f"{qid}_{w}.webp"
        if dst.exists():
            continue
        r = client.get("https://commons.wikimedia.org/wiki/Special:FilePath/" + httpx.URL(fname.replace(" ", "_")).path.lstrip("/"),
                       params={"width": w})
        if r.status_code != 200:
            ok = False; break
        im = Image.open(io.BytesIO(r.content)).convert("RGB")
        im.thumbnail((w, w * 2))
        im.save(dst, "WEBP", quality=80)
        time.sleep(0.3)
    return ok


# ---------- 5. запись ----------
def load_db(records, daily):
    sys.path.insert(0, str(ROOT))
    from sqlalchemy import select as sel
    from app.db import SessionLocal
    from app.models import MentionDaily, Person
    with SessionLocal() as db:
        existing = {p.wikidata_id: p for p in db.scalars(sel(Person))}
        for r in records:
            p = existing.get(r["wikidata_id"]) or Person(wikidata_id=r["wikidata_id"])
            for k, v in r.items():
                setattr(p, k, v)
            db.add(p)
        db.flush()
        for r in records:
            pid = existing.get(r["wikidata_id"]) or db.scalar(sel(Person).where(Person.wikidata_id == r["wikidata_id"]))
            db.query(MentionDaily).filter_by(person_id=pid.id).delete()
            for d, c in (daily.get(r["wikidata_id"]) or {}).items():
                db.add(MentionDaily(person_id=pid.id, date=date.fromisoformat(d), count=int(c)))
        db.commit()
    print(f"в БД записано {len(records)}", file=sys.stderr)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--n", type=int, default=500)
    ap.add_argument("--days", type=int, default=90)
    ap.add_argument("--projects", default="en,ru,de")
    ap.add_argument("--pool", type=int, default=3000, help="сколько топ-статей на проект проверять в Wikidata (ТЗ: 2000)")
    ap.add_argument("--news-pool", type=int, default=1500, help="сколько кандидатов проверять в GDELT (1 запрос ~6 с)")
    ap.add_argument("--source", default="gkg", choices=["gkg", "doc", "pageviews"],
                    help="gkg: от новостей (BigQuery CSV), doc: GDELT DOC по кандидатам Wikipedia, pageviews")
    ap.add_argument("--gkg-csv", default=str(VAR / "gkg_persons.csv"))
    ap.add_argument("--gkg-names", type=int, default=3500)
    ap.add_argument("--steps", default="views,resolve,news,photos,load")
    a = ap.parse_args()
    steps = a.steps.split(","); projects = a.projects.split(",")
    VAR.mkdir(parents=True, exist_ok=True)
    if a.source == "gkg":
        news = None
        rows, news = step_gkg(a.gkg_csv, a.gkg_names, a.n)
        print(f"прошли фильтры: {len(rows)}", file=sys.stderr)
        return finish(a, steps, rows, news)
    if "views" in steps:
        step_views(a.days, projects)
    views = json.loads((VAR / "views.json").read_text("utf-8"))
    end = date.today() - timedelta(days=2)
    cand = []
    for p, arts in views.items():
        tot = sorted(arts, key=lambda t: -sum(arts[t].values()))[:a.pool]
        cand += [(p, t) for t in tot]
    if "resolve" not in steps:
        return
    cache = step_resolve(cand)
    news = None
    if "news" in steps:
        rows = select(views, a.news_pool, cache, end)
        print(f"кандидатов для GDELT: {len(rows)}", file=sys.stderr)
        news = step_news(rows)
        # рейтинг по упоминаниям в новостях за 90 дней; просмотры Wikipedia — только как запасной признак
        rows = [(q, i, news_windows(news.get(q), end)) for q, i, _ in rows if news.get(q)]
        rows.sort(key=lambda r: -r[2][90])
        rows = rows[:a.n]
    else:
        rows = select(views, a.n, cache, end)
    print(f"прошли фильтры: {len(rows)}", file=sys.stderr)
    return finish(a, steps, rows, news)


def finish(a, steps, rows, news):
    if "photos" not in steps:
        return
    meta = commons_meta([i["image"].replace(" ", "_") for _, i, _ in rows])
    labels = fetch_labels([q for _, i, _ in rows for q in i["country"] + i["occupation"] + i["given"] + i["family"]])
    records, review = [], []
    for qid, i, v in rows:
        m = meta.get(i["image"].replace(" ", "_"))
        photo_ok = bool(m and m["free"]) and download_photo(qid, i["image"])
        name = pick(i["labels"], "en", "ru", "de")
        lab = lambda ids, *l: ", ".join(pick(labels.get(x, {}), *l) for x in ids)
        al = sorted({x for lg in ("en", "ru", "de") for x in [i["labels"].get(lg, "")] + i["aliases"].get(lg, []) if x and x != name})
        wp = next(((l, t) for l in ("en", "ru", "de", "nl") for t in [i["wiki"].get(l)] if t), None)
        records.append({
            "wikidata_id": qid, "display_name": name,
            "given_name": lab(i["given"], "en", "ru"), "family_name": lab(i["family"], "en", "ru"),
            "description": pick(i["desc"], "en", "ru", "de"), "country": lab(i["country"], "en", "ru"),
            "occupation": lab(i["occupation"], "en", "ru"),
            "wikipedia_url": f"https://{wp[0]}.wikipedia.org/wiki/{wp[1]}" if wp else "",
            "photo_path": qid if photo_ok else None,
            "photo_license": m["license"] if photo_ok else None, "photo_author": m["author"] if photo_ok else None,
            "aliases": al, "mentions_7d": v[7], "mentions_30d": v[30], "mentions_90d": v[90], "status": "active"})
        review.append([qid, name, records[-1]["description"], records[-1]["country"], v[90], "photo" if photo_ok else "NO-PHOTO"])
    with open(VAR / "review.csv", "w", newline="", encoding="utf-8-sig") as f:
        w = csv.writer(f); w.writerow(["qid", "name", "description", "country", "mentions_90d", "photo"]); w.writerows(review)
    if "load" in steps:
        load_db(records, news or {})


if __name__ == "__main__":
    main()
