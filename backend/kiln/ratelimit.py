"""Token-bucket rate limiting on Redis.

Each caller has a bucket that refills at a steady rate and holds a limited burst. A request takes
one token or is refused with the time until the next one. The refill-and-take runs as one Lua
script, so two requests arriving together cannot both spend the same token.
"""

import logging
import math
import time
from typing import Annotated

from fastapi import Depends, Request
from redis.asyncio import Redis
from redis.exceptions import RedisError

from kiln import config
from kiln.errors import api_error

log = logging.getLogger("kiln.ratelimit")

# The caller passes the time in so a test can control it, and so every script run sees one clock.
# The reply is a string because Redis would truncate a Lua number to an integer.
BUCKET = """
local capacity = tonumber(ARGV[1])
local refill   = tonumber(ARGV[2])
local now      = tonumber(ARGV[3])

local state  = redis.call('HMGET', KEYS[1], 'tokens', 'at')
local tokens = tonumber(state[1])
local at     = tonumber(state[2])
if tokens == nil then
  tokens = capacity
  at = now
end

tokens = math.min(capacity, tokens + math.max(0, now - at) * refill)
local wait = 0
if tokens >= 1 then
  tokens = tokens - 1
else
  wait = (1 - tokens) / refill
end

redis.call('HSET', KEYS[1], 'tokens', tokens, 'at', now)
-- A bucket that has had time to fill up again is the same as no bucket.
redis.call('EXPIRE', KEYS[1], math.ceil(capacity / refill) + 1)
return tostring(wait)
"""

_client: Redis | None = None


def get_redis() -> Redis:
    global _client
    if _client is None:
        _client = Redis.from_url(config.REDIS_URL)
    return _client


RedisDep = Annotated[Redis, Depends(get_redis)]


async def take(redis: Redis, key: str, rate: tuple[int, float], now: float | None = None) -> float:
    """Spend one token. Returns 0 if allowed, otherwise the seconds until one is available."""
    capacity, per_second = rate
    run = redis.register_script(BUCKET)
    wait = await run(keys=[key], args=[capacity, per_second, time.time() if now is None else now])
    return float(wait)


async def check(redis: Redis, key: str, rate: tuple[int, float]) -> None:
    try:
        wait = await take(redis, key, rate)
    except RedisError:
        # Redis being down should not take the API down with it.
        log.warning("rate limiter unavailable, letting the request through", exc_info=True)
        return
    if wait > 0:
        raise api_error(429, "Too many requests", headers={"Retry-After": str(math.ceil(wait))})


async def limit_ip(request: Request, redis: RedisDep) -> None:
    # Behind a proxy this is the proxy's address unless uvicorn runs with --proxy-headers.
    host = request.client.host if request.client else "unknown"
    await check(redis, f"rl:ip:{host}", config.AUTH_RATE)
