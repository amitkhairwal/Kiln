"""Entry point for the worker: python -m kiln.worker"""

import asyncio
import contextlib
import logging
import signal

from kiln import config
from kiln.db import Session
from kiln.driver import DockerDriver
from kiln.reconciler import reconcile_one

log = logging.getLogger("kiln.worker")


async def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s")
    driver = DockerDriver()
    stop = asyncio.Event()
    # As PID 1 in a container Python ignores SIGTERM unless it is told not to.
    for sig in (signal.SIGTERM, signal.SIGINT):
        asyncio.get_running_loop().add_signal_handler(sig, stop.set)

    log.info("worker started")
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
    log.info("worker stopped")


if __name__ == "__main__":
    asyncio.run(main())
