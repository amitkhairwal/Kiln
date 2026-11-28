"""Makes Docker match what the database says.

One instance is handled per transaction, holding its row lock (FOR UPDATE SKIP LOCKED), so any
number of workers can run side by side and none of them will touch the same instance. The API
asks for the same lock with NOWAIT, so while a container operation is in flight the API answers
"busy" instead of hanging behind it.
"""

import asyncio
import logging
from datetime import timedelta

from sqlalchemy import Select, and_, func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from kiln import config
from kiln.driver import Driver, DriverError, Observed, Spec
from kiln.models import Instance, Plan
from kiln.states import move

log = logging.getLogger("kiln.reconciler")

# Someone asked for something and the worker has not finished it.
PENDING = ("provisioning", "booting", "shutting_down", "deleting")
# Nothing is pending, but Docker can still change underneath us, so look now and then.
RESTING = ("running", "stopped")


def needs_work(drift_seconds: float) -> Select[Instance]:
    stale = or_(
        Instance.checked_at.is_(None),
        Instance.checked_at < func.now() - timedelta(seconds=drift_seconds),
    )
    return (
        select(Instance)
        .where(or_(Instance.status.in_(PENDING), and_(Instance.status.in_(RESTING), stale)))
        .order_by(Instance.checked_at.nulls_first(), Instance.id)
    )


async def reconcile_one(
    sessions: async_sessionmaker[AsyncSession],
    driver: Driver,
    drift_seconds: float = config.DRIFT_SECONDS,
) -> bool:
    """Handle one instance. False means nothing to do, or Docker could not be reached."""
    async with sessions() as session, session.begin():
        query = needs_work(drift_seconds).limit(1).with_for_update(skip_locked=True)
        inst = await session.scalar(query)
        if inst is None:
            return False
        return await reconcile(session, driver, inst)


async def reconcile(session: AsyncSession, driver: Driver, inst: Instance) -> bool:
    inst.checked_at = func.now()
    try:
        observed = await asyncio.to_thread(driver.inspect, inst.id)
    except DriverError as e:
        # A daemon that is down says nothing about this instance, so do not mark it failed.
        log.warning("instance %s: cannot reach docker: %s", inst.id, e)
        return False
    try:
        await converge(session, driver, inst, observed)
    except DriverError as e:
        log.error("instance %s: %s", inst.id, e)
        move(session, inst, "failed", str(e))
    return True


async def converge(
    session: AsyncSession, driver: Driver, inst: Instance, observed: Observed | None
) -> None:
    match inst.status:
        case "provisioning" | "booting":
            if observed is None:
                plan = await session.get_one(Plan, inst.plan_id)
                spec = Spec(
                    inst.id, inst.user_id, inst.label, inst.image, plan.cpu_millis, plan.memory_mb
                )
                observed = await asyncio.to_thread(driver.create_and_start, spec)
            elif not observed.running:
                observed = await asyncio.to_thread(driver.start, inst.id)
            inst.container_id = observed.container_id
            inst.port = observed.host_port
            move(session, inst, "running", "container started")

        case "shutting_down":
            if observed and observed.running:
                await asyncio.to_thread(driver.stop, inst.id)
            inst.port = None
            move(session, inst, "stopped", "container stopped")

        case "deleting":
            if observed:
                await asyncio.to_thread(driver.remove, inst.id)
            inst.container_id = None
            inst.port = None
            inst.deleted_at = func.now()
            move(session, inst, "deleted", "container removed")

        case "running":
            if observed is None:
                move(session, inst, "provisioning", "container is gone, creating a new one")
            elif not observed.running:
                move(session, inst, "booting", "container exited, restarting it")
            elif observed.host_port != inst.port:
                # Restarted outside kiln: same container, new host port.
                log.info("instance %s: port is now %s", inst.id, observed.host_port)
                inst.port = observed.host_port

        case "stopped":
            if observed and observed.running:
                log.warning("instance %s: stopped, but its container is running; stopping", inst.id)
                await asyncio.to_thread(driver.stop, inst.id)
