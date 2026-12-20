"""Токен устройства, хеш IP, ALTCHA (proof-of-work), простой rate limit. ТЗ 3.7."""
import base64, hashlib, hmac, json, secrets, time
from collections import defaultdict, deque
from datetime import datetime, timezone

from fastapi import Request
from itsdangerous import BadSignature, URLSafeSerializer

from .config import settings

_ser = URLSafeSerializer(settings.secret_key, salt="device-token")
COOKIE = "vt"


def issue_token() -> str:
    return _ser.dumps({"i": secrets.token_hex(16), "t": int(time.time())})


def read_token(raw: str | None) -> dict | None:
    if not raw:
        return None
    try:
        d = _ser.loads(raw)
        return d if isinstance(d, dict) and "i" in d and "t" in d else None
    except BadSignature:
        return None


def token_from_request(request: Request, body_token: str | None = None) -> tuple[str | None, dict | None]:
    """Cookie в приоритете; localStorage-копия (в теле запроса) — запасной вариант."""
    for raw in (request.cookies.get(COOKIE), body_token):
        d = read_token(raw)
        if d:
            return raw, d
    return None, None


def _h(msg: str) -> str:
    return hmac.new(settings.hmac_secret.encode(), msg.encode(), hashlib.sha256).hexdigest()


def token_hash(tok: dict) -> str:
    return _h("tok:" + tok["i"])


def client_ip(request: Request) -> str:
    if settings.trust_proxy:
        xf = request.headers.get("x-forwarded-for", "")
        if xf:
            return xf.split(",")[0].strip()
    return request.client.host if request.client else "0.0.0.0"


def ip_hash(ip: str, now: datetime | None = None) -> str:
    """HMAC(secret, ip + salt_month): сам IP не хранится (ТЗ 3.7 п.3)."""
    now = now or datetime.now(timezone.utc)
    return _h(f"ip:{ip}:{now:%Y-%m}")


def same_origin(request: Request) -> bool:
    """CSRF: POST принимаем только со своего origin (JSON без preflight с чужого сайта не отправить)."""
    origin = request.headers.get("origin")
    if origin:
        return origin.split("://", 1)[-1] == request.headers.get("host")
    return request.headers.get("sec-fetch-site", "same-origin") in ("same-origin", "none")


# ---------- ALTCHA ----------
MAXNUMBER = 20_000
_used: dict[str, float] = {}  # shortcut: защита от повтора в памяти процесса; при нескольких воркерах — вынести в БД/Redis


def altcha_challenge() -> dict:
    salt = secrets.token_hex(12) + f"?expires={int(time.time()) + 600}"
    number = secrets.randbelow(MAXNUMBER)
    challenge = hashlib.sha256((salt + str(number)).encode()).hexdigest()
    return {"algorithm": "SHA-256", "challenge": challenge, "salt": salt, "maxnumber": MAXNUMBER,
            "signature": hmac.new(settings.secret_key.encode(), challenge.encode(), hashlib.sha256).hexdigest()}


def altcha_verify(payload_b64: str | None) -> bool:
    if not settings.captcha_enabled:
        return True
    try:
        p = json.loads(base64.b64decode(payload_b64 or ""))
        ch, salt, num = p["challenge"], p["salt"], int(p["number"])
        if p.get("algorithm") != "SHA-256" or not (0 <= num <= MAXNUMBER):
            return False
        sig = hmac.new(settings.secret_key.encode(), ch.encode(), hashlib.sha256).hexdigest()
        if not hmac.compare_digest(sig, p["signature"]):
            return False
        if hashlib.sha256((salt + str(num)).encode()).hexdigest() != ch:
            return False
        exp = int(salt.split("expires=")[1])
        now = time.time()
        if exp < now or ch in _used:
            return False
        for k in [k for k, v in _used.items() if v < now]:
            del _used[k]
        _used[ch] = exp
        return True
    except Exception:
        return False


# ---------- rate limit (в памяти процесса) ----------
class RateLimiter:
    def __init__(self, limit: int, window: int):
        self.limit, self.window, self.hits = limit, window, defaultdict(deque)

    def allow(self, key: str) -> bool:
        now, q = time.time(), self.hits[key]
        while q and q[0] < now - self.window:
            q.popleft()
        if len(q) >= self.limit:
            return False
        q.append(now)
        return True


post_limit_ip = RateLimiter(20, 60)
post_limit_token = RateLimiter(10, 60)


def net_hash(ip: str, now: datetime | None = None) -> str:
    """HMAC подсети (/24 для IPv4, /48 для IPv6) — для поиска всплесков с одной сети; сам адрес не хранится."""
    import ipaddress
    now = now or datetime.now(timezone.utc)
    try:
        a = ipaddress.ip_address(ip)
        net = ipaddress.ip_network(f"{ip}/{24 if a.version == 4 else 48}", strict=False)
    except ValueError:
        net = ip
    return _h(f"net:{net}:{now:%Y-%m}")
