"""Redis-backed distributed rate-limit initialization and checks."""

from __future__ import annotations

import inspect
import logging
import os
import threading
import time
from collections import deque

from fastapi import HTTPException, Request

import config

logger = logging.getLogger(__name__)

try:
    import redis.asyncio as redis
    from fastapi_limiter import FastAPILimiter
    from fastapi_limiter.depends import RateLimiter
except Exception:
    FastAPILimiter = None
    RateLimiter = None
    redis = None

ready = False


class DesktopLimiter:
    """One quota for this desktop, independent of client-supplied identifiers."""

    def __init__(self, clock=time.monotonic):
        self.clock = clock
        self.times = deque(maxlen=10)
        self.lock = threading.Lock()

    def check(self):
        with self.lock:
            now = self.clock()
            while self.times and now - self.times[0] >= 60:
                self.times.popleft()
            if len(self.times) >= 10:
                raise HTTPException(
                    429,
                    "Too many requests",
                    headers={"Retry-After": str(max(1, int(61 - now + self.times[0])))},
                )
            self.times.append(now)


local_limiter = None


async def initialize() -> None:
    global ready, local_limiter
    ready = False
    local_limiter = None
    if (
        config.LOCAL_DESKTOP_MODE
        and not config.WEB_SAFE_MODE
        and config.RATE_LIMIT_BACKEND in {"local", "auto"}
    ):
        local_limiter = DesktopLimiter()
        ready = True
        return
    if FastAPILimiter is None or redis is None:
        logger.info("Rate limiter libraries not available; skipping init")
        return
    redis_url = os.environ.get("REDIS_URL", "redis://localhost:6379")
    try:
        redis_client = redis.from_url(redis_url, encoding="utf-8", decode_responses=True)
        await redis_client.ping()
        init_result = FastAPILimiter.init(redis_client)
        if inspect.isawaitable(init_result):
            await init_result
        ready = True
        logger.info("Rate limiter initialized with Redis")
    except Exception:
        ready = False
        logger.warning("Redis rate limiter unavailable")


def _handle_unavailable() -> None:
    if getattr(config, "RATE_LIMIT_FAIL_OPEN", True):
        return
    raise HTTPException(status_code=503, detail="Rate limiter unavailable")


async def check(request: Request) -> None:
    if local_limiter is not None:
        if not ready or not config.LOCAL_DESKTOP_MODE or config.WEB_SAFE_MODE:
            raise HTTPException(503, "Rate limiter unavailable")
        return local_limiter.check()
    if RateLimiter is None or FastAPILimiter is None or not ready:
        return _handle_unavailable()
    if not getattr(FastAPILimiter, "redis", None):
        return _handle_unavailable()
    try:
        await RateLimiter(times=10, seconds=60)(request)
    except HTTPException:
        raise
    except Exception:
        logger.exception("Rate limiter check failed")
        return _handle_unavailable()
