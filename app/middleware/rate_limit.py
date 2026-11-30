"""
In-memory sliding-window rate limiter (ASGI middleware).

Limits:
  /v1/private/*   → 120 req/min  keyed by X-API-KEY header
  /v1/public/*    → 300 req/min  keyed by client IP
  /admin/login    →  10 req/min  keyed by client IP  (brute-force protection)

No external dependency required (asyncio single-threaded event loop
guarantees that the deque accesses are safe without locking).
"""
from __future__ import annotations

import json
import time
from collections import defaultdict, deque

from app.config import settings

PRIVATE_LIMIT = 120  # requests per window
PUBLIC_LIMIT = 300
ADMIN_LOGIN_LIMIT = 10
WINDOW = 60.0        # seconds

# Global sliding-window buckets: rl_key → deque[monotonic timestamp]
_buckets: dict[str, deque[float]] = defaultdict(deque)


def _check(key: str, limit: int) -> tuple[bool, int]:
    """Sliding window check. Returns (allowed, remaining_after_this_request)."""
    now = time.monotonic()
    cutoff = now - WINDOW
    bucket = _buckets[key]
    while bucket and bucket[0] < cutoff:
        bucket.popleft()
    if len(bucket) >= limit:
        return False, 0
    bucket.append(now)
    return True, limit - len(bucket)


def client_ip(scope) -> str:
    """Real client IP: the trusted proxy header if configured, else the peer."""
    header = settings.CLIENT_IP_HEADER.lower().encode()
    if header:
        for k, v in scope.get("headers", []):
            if k.lower() == header and v:
                return v.decode("latin-1").strip()
    client = scope.get("client")
    return client[0] if client else "unknown"


def _clear_buckets() -> None:
    """Test helper: reset all rate-limit state."""
    _buckets.clear()


class RateLimitMiddleware:
    """Apply rate limiting to /v1/private/* and /v1/public/* routes."""

    def __init__(self, app) -> None:
        self.app = app

    async def __call__(self, scope, receive, send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        path: str = scope.get("path", "")

        method: str = scope.get("method", "GET")

        if path == "/admin/login" and method == "POST":
            rl_key = f"login:{client_ip(scope)}"
            limit = ADMIN_LOGIN_LIMIT

        elif path.startswith("/v1/private/"):
            headers = {k.lower(): v for k, v in scope.get("headers", [])}
            api_key = headers.get(b"x-api-key", b"").decode("latin-1")
            rl_key = f"priv:{api_key or client_ip(scope)}"
            limit = PRIVATE_LIMIT

        elif path.startswith("/v1/public/"):
            rl_key = f"pub:{client_ip(scope)}"
            limit = PUBLIC_LIMIT

        else:
            await self.app(scope, receive, send)
            return

        allowed, remaining = _check(rl_key, limit)

        if not allowed:
            body = json.dumps({
                "error": {
                    "code": "RATE_LIMITED",
                    "message": f"Too many requests. Limit: {limit}/min",
                }
            }).encode()
            await send({
                "type": "http.response.start",
                "status": 429,
                "headers": [
                    [b"content-type", b"application/json"],
                    [b"x-ratelimit-limit", str(limit).encode()],
                    [b"x-ratelimit-remaining", b"0"],
                    [b"retry-after", b"60"],
                ],
            })
            await send({"type": "http.response.body", "body": body, "more_body": False})
            return

        # Inject rate-limit headers into the normal response
        async def patched_send(event: dict) -> None:
            if event["type"] == "http.response.start":
                headers = list(event.get("headers", []))
                headers += [
                    [b"x-ratelimit-limit", str(limit).encode()],
                    [b"x-ratelimit-remaining", str(remaining).encode()],
                ]
                event = {**event, "headers": headers}
            await send(event)

        await self.app(scope, receive, patched_send)
