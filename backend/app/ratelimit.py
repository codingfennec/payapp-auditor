"""Sliding-window API rate limiting middleware.

Per client IP, at most ``RATE_LIMIT_PER_MIN`` requests per rolling 60s
window over ``/api/*``. Over the limit → 429 with a ``Retry-After`` header
(seconds until the oldest request leaves the window). ``/api/health`` is
exempt so monitoring pings are never throttled. The window is in-process
memory: enough for a single-node SQLite app, and resets on restart.
"""
from __future__ import annotations

import os
import time
from collections import defaultdict, deque

from fastapi import Request, Response
from starlette.middleware.base import BaseHTTPMiddleware

WINDOW_SECONDS = 60.0
_hits: dict[str, deque[float]] = defaultdict(deque)


def _limit_per_min() -> int:
    # Read per request so tests can tighten the limit without re-importing.
    return int(os.environ.get("RATE_LIMIT_PER_MIN", "600"))


def reset() -> None:
    """Drop all recorded hits (used by tests)."""
    _hits.clear()


class RateLimitMiddleware(BaseHTTPMiddleware):
    async def dispatch(self, request: Request, call_next) -> Response:
        path = request.url.path
        if not path.startswith("/api") or path == "/api/health":
            return await call_next(request)
        ip = request.client.host if request.client else "unknown"
        now = time.monotonic()
        window = _hits[ip]
        cutoff = now - WINDOW_SECONDS
        while window and window[0] <= cutoff:
            window.popleft()
        limit = _limit_per_min()
        if len(window) >= limit:
            retry_after = max(1, int(window[0] + WINDOW_SECONDS - now) + 1)
            return Response(
                status_code=429,
                content=b'{"detail": "Rate limit exceeded, slow down."}',
                media_type="application/json",
                headers={"Retry-After": str(retry_after)},
            )
        window.append(now)
        return await call_next(request)
