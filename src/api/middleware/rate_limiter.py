"""Sliding-window in-memory rate limiter middleware.

Limits each client IP to RATE_LIMIT_REQUESTS requests per
RATE_LIMIT_WINDOW_SECONDS window. Excess requests receive HTTP 429.

For multi-worker or multi-instance deployments, replace the in-memory
store with a Redis-backed counter (e.g. using redis-py with INCR + EXPIRE).

Environment variables
---------------------
RATE_LIMIT_REQUESTS         Max requests per window per IP (default: 60)
RATE_LIMIT_WINDOW_SECONDS   Rolling window size in seconds  (default: 60)
"""

import os
import time
from collections import defaultdict, deque
from threading import Lock

from fastapi import Request, Response
from starlette.middleware.base import BaseHTTPMiddleware
from starlette.types import ASGIApp

_LIMIT   = int(os.getenv("RATE_LIMIT_REQUESTS", "60"))
_WINDOW  = int(os.getenv("RATE_LIMIT_WINDOW_SECONDS", "60"))

# Paths that bypass rate limiting (health/metrics must never be throttled).
_EXEMPT_PATHS = {"/health", "/metrics", "/docs", "/redoc", "/openapi.json"}


class RateLimitMiddleware(BaseHTTPMiddleware):
    """Per-IP sliding-window rate limiter."""

    def __init__(self, app: ASGIApp) -> None:
        super().__init__(app)
        # {ip: deque of request timestamps}
        self._windows: dict[str, deque] = defaultdict(deque)
        self._lock = Lock()

    def _client_ip(self, request: Request) -> str:
        # Respect X-Forwarded-For when running behind a reverse proxy.
        forwarded = request.headers.get("X-Forwarded-For")
        if forwarded:
            return forwarded.split(",")[0].strip()
        return request.client.host if request.client else "unknown"

    async def dispatch(self, request: Request, call_next) -> Response:
        if request.url.path in _EXEMPT_PATHS:
            return await call_next(request)

        ip  = self._client_ip(request)
        now = time.monotonic()

        with self._lock:
            window = self._windows[ip]
            # Drop timestamps outside the rolling window.
            while window and window[0] < now - _WINDOW:
                window.popleft()

            if len(window) >= _LIMIT:
                retry_after = int(_WINDOW - (now - window[0])) + 1
                return Response(
                    content='{"detail":"Too many requests. Please slow down."}',
                    status_code=429,
                    media_type="application/json",
                    headers={"Retry-After": str(retry_after)},
                )

            window.append(now)

        return await call_next(request)
