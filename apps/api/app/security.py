"""Keys, signed tokens, webhook signatures, and request limits.

Nothing here holds state that must survive a restart except the API key and
passcode hashes, which live in the database."""

import base64
import hashlib
import hmac
import secrets
import time
from collections import defaultdict, deque

from app.config import get_settings

KEY_PREFIX = {"live": "lk_live_", "test": "lk_test_"}
MEMBER_TTL = 30 * 24 * 60 * 60
STAFF_TTL = 8 * 60 * 60

# A secret for this process when none is configured, so tokens still work in
# local development. They stop verifying after a restart, which is fine there.
_process_secret = secrets.token_bytes(32)


def _secret() -> bytes:
    configured = get_settings().lookout_session_secret
    return configured.encode() if configured else _process_secret


def sessions_enforced() -> bool:
    return bool(get_settings().lookout_session_secret)


# ---------- API keys ----------


def new_api_key(mode: str = "test") -> str:
    return KEY_PREFIX[mode] + secrets.token_urlsafe(32)


def hash_key(key: str) -> str:
    return hashlib.sha256(key.encode()).hexdigest()


def key_prefix(key: str) -> str:
    return key[:14]


# ---------- Passcodes ----------


def hash_passcode(passcode: str) -> str:
    salt = secrets.token_bytes(16)
    digest = hashlib.scrypt(passcode.encode(), salt=salt, n=2**14, r=8, p=1)
    return "scrypt$" + base64.b64encode(salt).decode() + "$" + base64.b64encode(digest).decode()


def check_passcode(passcode: str, stored: str) -> bool:
    try:
        _scheme, salt, digest = stored.split("$")
        expected = base64.b64decode(digest)
        actual = hashlib.scrypt(passcode.encode(), salt=base64.b64decode(salt), n=2**14, r=8, p=1)
    except (ValueError, TypeError):
        return False
    return hmac.compare_digest(actual, expected)


# ---------- Signed tokens ----------


def _sign(payload: str) -> str:
    return hmac.new(_secret(), payload.encode(), hashlib.sha256).hexdigest()[:40]


def issue(kind: str, subject: str, ttl: int) -> str:
    """kind.subject.expiry.signature. subject must not contain dots."""
    expires = int(time.time()) + ttl
    payload = f"{kind}.{subject}.{expires}"
    return f"{payload}.{_sign(payload)}"


def verify(token: str | None, kind: str) -> str | None:
    """The subject of a valid, unexpired token of this kind, else None."""
    if not token:
        return None
    parts = token.split(".")
    if len(parts) != 4 or parts[0] != kind:
        return None
    payload = ".".join(parts[:3])
    if not hmac.compare_digest(_sign(payload).encode(), parts[3].encode()):
        return None
    try:
        if int(parts[2]) < time.time():
            return None
    except ValueError:
        return None
    return parts[1]


def member_token(user_id: str) -> str:
    return issue("m", user_id, MEMBER_TTL)


def staff_token(institution_id: str) -> str:
    return issue("s", institution_id, STAFF_TTL)


# ---------- Outbound webhooks ----------


def new_webhook_secret() -> str:
    return "whsec_" + secrets.token_urlsafe(24)


def webhook_signature(secret: str, body: bytes, timestamp: int | None = None) -> str:
    """Lookout-Signature header: t=<unix>,v1=<hex HMAC-SHA256 of "t.body">."""
    t = int(time.time()) if timestamp is None else timestamp
    mac = hmac.new(secret.encode(), f"{t}.".encode() + body, hashlib.sha256).hexdigest()
    return f"t={t},v1={mac}"


def check_webhook_signature(secret: str, body: bytes, header: str, tolerance: int = 300) -> bool:
    try:
        fields = dict(part.split("=", 1) for part in header.split(","))
        t = int(fields["t"])
        given = fields["v1"]
    except (KeyError, ValueError):
        return False
    if abs(time.time() - t) > tolerance:
        return False
    expected = webhook_signature(secret, body, t).split("v1=", 1)[1]
    return hmac.compare_digest(expected, given)


# ---------- Request limits ----------


class RateLimiter:
    """Sliding-window limit per (bucket, client). In memory, so it is per
    process; one API process serves the demo. Behind several processes this
    moves to Redis with the same interface."""

    SWEEP_EVERY = 1000

    def __init__(self) -> None:
        self.hits: dict[tuple[str, str], deque[float]] = defaultdict(deque)
        self.calls = 0

    def _sweep(self, now: float) -> None:
        # Longest window is 300s; anything idle for longer has nothing to count.
        for key in [k for k, q in self.hits.items() if not q or now - q[-1] > 300]:
            del self.hits[key]

    def allow(self, bucket: str, client: str, limit: int, window: float) -> tuple[bool, int]:
        now = time.monotonic()
        self.calls += 1
        if self.calls % self.SWEEP_EVERY == 0:
            self._sweep(now)
        queue = self.hits[(bucket, client)]
        while queue and now - queue[0] > window:
            queue.popleft()
        if len(queue) >= limit:
            retry = int(window - (now - queue[0])) + 1
            return False, retry
        queue.append(now)
        return True, 0

    def reset(self) -> None:
        self.hits.clear()


# (path prefix, method) -> (bucket, limit, window seconds). First match wins.
LIMITS: list[tuple[str, str, str, int, int]] = [
    ("/setup", "POST", "setup", 5, 60),
    ("/console/login", "POST", "login", 8, 300),
    ("/numbers/report", "POST", "report", 10, 60),
    ("/scan", "POST", "scan", 20, 60),
    ("/check", "POST", "check", 30, 60),
    ("/message-check", "POST", "check", 30, 60),
    ("/paypal/orders", "POST", "check", 30, 60),
    ("/voice/call", "POST", "call", 3, 300),
    ("/approvals", "POST", "decide", 30, 60),
    ("/v1/", "*", "v1", 240, 60),
    ("/console/", "*", "console", 240, 60),
]


def limit_for(path: str, method: str) -> tuple[str, int, int] | None:
    for prefix, verb, bucket, limit, window in LIMITS:
        if path.startswith(prefix) and (verb == "*" or verb == method):
            return bucket, limit, window
    return None


limiter = RateLimiter()
