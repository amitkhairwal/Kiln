"""Entry point for the worker: python -m kiln.worker"""

import asyncio
import contextlib
import logging
import signal

from kiln import config
from kiln.db import Session
from kiln.driver import DockerDriver, Driver
from kiln.ratelimit import get_redis
from kiln.reconciler import reconcile_one
from kiln.stats import stats_loop

log = logging.getLogger("kiln.worker")


async def reconcile_loop(driver: Driver, stop: asyncio.Event) -> None:
    while not stop.is_set():
        try:
            worked = await reconcile_one(Session, driver)
        except Exception:
            # The database may be restarting or not migrated yet. Wait and look again.
            log.exception("reconcile failed")
            worked = False
        if not worked:
            with contextlib.suppress(TimeoutError):
                await asyncio.wait_for(stop.wait(), config.POLL_SECONDS)


async def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s")
    driver = DockerDriver()
    stop = asyncio.Event()
    # As PID 1 in a container Python ignores SIGTERM unless it is told not to.
    for sig in (signal.SIGTERM, signal.SIGINT):
        asyncio.get_running_loop().add_signal_handler(sig, stop.set)

    log.info("worker started")
    # Stats run beside reconciling, so a slow sample never holds up a start or a stop.
    await asyncio.gather(reconcile_loop(driver, stop), stats_loop(get_redis(), driver, stop))
    log.info("worker stopped")


if __name__ == "__main__":
    asyncio.run(main())
