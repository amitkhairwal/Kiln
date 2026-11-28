"""Live instance stats, sampled only while someone is watching.

Asking Docker for stats takes about a second per container, so sampling every running instance
all the time would cost a lot to feed screens nobody has open. Instead:

- The API keeps a short-lived Redis key, stats:watch:<id>, alive for as long as a browser holds a
  stats socket open for that instance.
- The worker looks for those keys every couple of seconds, samples just those instances, and
  publishes each sample on the channel stats:<id>.
- The API forwards whatever arrives on that channel to the browser.

When the last viewer leaves, the key expires and the sampling stops by itself.
"""

import asyncio
import contextlib
import json
import logging
from dataclasses import asdict
from datetime import UTC, datetime

from redis.asyncio import Redis

from kiln.driver import Driver, DriverError

log = logging.getLogger("kiln.stats")

WATCH_TTL_SECONDS = 15
WATCH_PREFIX = "stats:watch:"
SAMPLE_SECONDS = 2.0


def watch_key(instance_id: int) -> str:
    return f"{WATCH_PREFIX}{instance_id}"


def channel(instance_id: int) -> str:
    return f"stats:{instance_id}"


async def watched_instances(redis: Redis) -> list[int]:
    ids = []
    async for key in redis.scan_iter(match=f"{WATCH_PREFIX}*"):
        text = key.decode() if isinstance(key, bytes) else key
        ids.append(int(text.removeprefix(WATCH_PREFIX)))
    return ids


async def sample(redis: Redis, driver: Driver, instance_id: int) -> None:
    try:
        stats = await asyncio.to_thread(driver.stats, instance_id)
    except DriverError as e:
        log.warning("instance %s: %s", instance_id, e)
        return
    message = {"at": datetime.now(UTC).isoformat(), "running": stats is not None}
    if stats is not None:
        message.update(asdict(stats))
    await redis.publish(channel(instance_id), json.dumps(message))


async def publish_tick(redis: Redis, driver: Driver) -> int:
    """Sample every watched instance once, in parallel. Returns how many were watched."""
    ids = await watched_instances(redis)
    await asyncio.gather(*(sample(redis, driver, i) for i in ids))
    return len(ids)


async def stats_loop(redis: Redis, driver: Driver, stop: asyncio.Event) -> None:
    loop = asyncio.get_running_loop()
    while not stop.is_set():
        started = loop.time()
        try:
            await publish_tick(redis, driver)
        except Exception:
            # Redis may be restarting. Try again next round.
            log.exception("stats sampling failed")
        pause = max(0.0, SAMPLE_SECONDS - (loop.time() - started))
        with contextlib.suppress(TimeoutError):
            await asyncio.wait_for(stop.wait(), pause)
