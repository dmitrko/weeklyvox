"""Простой нагрузочный тест: python -m tools.loadtest http://127.0.0.1:8765 [клиентов] [секунд]
Каждый «посетитель» открывает главную и страницы, ищет людей и голосует (если лимиты позволяют). Печатает RPS и задержки."""
import statistics, sys, threading, time

import httpx

base = sys.argv[1] if len(sys.argv) > 1 else "http://127.0.0.1:8765"
clients = int(sys.argv[2]) if len(sys.argv) > 2 else 20
secs = int(sys.argv[3]) if len(sys.argv) > 3 else 15
lat, codes = [], {}
lock = threading.Lock()


def hit(c, method, url, **kw):
    t = time.perf_counter()
    try:
        r = c.request(method, base + url, **kw)
        code = r.status_code
    except Exception:
        code = 0
    dt = time.perf_counter() - t
    with lock:
        lat.append(dt); codes[(url.split("?")[0], code)] = codes.get((url.split("?")[0], code), 0) + 1


def visitor(stop):
    with httpx.Client(timeout=10, headers={"Origin": base}) as c:
        while time.time() < stop:
            hit(c, "GET", "/"); hit(c, "GET", "/vote")
            for q in ("pu", "bi", "tr"):
                hit(c, "GET", f"/api/persons?q={q}")
            hit(c, "POST", "/api/vote", json={"plus_id": 1, "minus_id": 2})
            hit(c, "GET", "/days"); hit(c, "GET", "/integrity")


stop = time.time() + secs
ts = [threading.Thread(target=visitor, args=(stop,)) for _ in range(clients)]
[t.start() for t in ts]; [t.join() for t in ts]
lat.sort()
print(f"запросов: {len(lat)}, RPS: {len(lat)/secs:.0f}, p50: {statistics.median(lat)*1000:.0f} мс, p95: {lat[int(len(lat)*.95)]*1000:.0f} мс, max: {lat[-1]*1000:.0f} мс")
for k, v in sorted(codes.items()):
    print(k, v)
