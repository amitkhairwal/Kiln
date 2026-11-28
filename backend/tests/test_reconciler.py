import asyncio
import time
from collections.abc import Awaitable, Callable

import pytest
from httpx import AsyncClient

from kiln.driver import Driver
from kiln.reconciler import reconcile_one
from tests.conftest import Sessions
from tests.fake_driver import FakeDriver

pytestmark = pytest.mark.anyio

Login = Callable[[str], Awaitable[dict[str, str]]]
Settle = Callable[[Driver], Awaitable[int]]
BODY = {"label": "web-1", "plan_id": "kiln-small", "image": "whoami"}


async def launch(client: AsyncClient, login: Login) -> tuple[int, dict[str, str]]:
    headers = await login("a@example.com")
    r = await client.post("/instances", json=BODY, headers=headers)
    return r.json()["id"], headers


async def history(client: AsyncClient, headers: dict[str, str], iid: int) -> list[str]:
    r = await client.get(f"/instances/{iid}/events", headers=headers)
    return [e["to_status"] for e in reversed(r.json()["data"])]


async def test_new_instance_gets_a_container_sized_by_its_plan(
    client: AsyncClient, login: Login, driver: FakeDriver, settle: Settle
) -> None:
    iid, headers = await launch(client, login)
    await settle(driver)

    assert (await client.get(f"/instances/{iid}", headers=headers)).json()["status"] == "running"
    spec = driver.specs[iid]
    assert (spec.cpu_millis, spec.memory_mb, spec.image) == (1000, 512, "whoami")


async def test_a_killed_container_is_brought_back(
    client: AsyncClient, login: Login, driver: FakeDriver, settle: Settle, sessions: Sessions
) -> None:
    iid, headers = await launch(client, login)
    await settle(driver)
    first = driver.containers[iid].container_id

    driver.kill(iid)
    assert await reconcile_one(sessions, driver, drift_seconds=0)  # notices it
    await settle(driver)

    assert driver.containers[iid].running
    assert driver.containers[iid].container_id == first  # restarted, not recreated
    assert await history(client, headers, iid) == ["provisioning", "running", "booting", "running"]


async def test_a_deleted_container_is_recreated(
    client: AsyncClient, login: Login, driver: FakeDriver, settle: Settle, sessions: Sessions
) -> None:
    iid, headers = await launch(client, login)
    await settle(driver)

    driver.vanish(iid)
    assert await reconcile_one(sessions, driver, drift_seconds=0)
    await settle(driver)

    assert driver.creates == 2
    assert driver.containers[iid].running
    assert (await client.get(f"/instances/{iid}", headers=headers)).json()["status"] == "running"


async def test_a_stopped_instance_is_left_alone(
    client: AsyncClient, login: Login, driver: FakeDriver, settle: Settle, sessions: Sessions
) -> None:
    iid, headers = await launch(client, login)
    await settle(driver)
    await client.post(f"/instances/{iid}/stop", headers=headers)
    await settle(driver)

    await reconcile_one(sessions, driver, drift_seconds=0)
    assert not driver.containers[iid].running
    assert (await client.get(f"/instances/{iid}", headers=headers)).json()["status"] == "stopped"


async def test_a_container_started_behind_our_back_is_stopped_again(
    client: AsyncClient, login: Login, driver: FakeDriver, settle: Settle, sessions: Sessions
) -> None:
    iid, headers = await launch(client, login)
    await settle(driver)
    await client.post(f"/instances/{iid}/stop", headers=headers)
    await settle(driver)

    driver.start(iid)
    await reconcile_one(sessions, driver, drift_seconds=0)
    assert not driver.containers[iid].running


async def test_a_failed_create_marks_the_instance_failed_with_the_reason(
    client: AsyncClient, login: Login, driver: FakeDriver, settle: Settle
) -> None:
    iid, headers = await launch(client, login)
    driver.fail_create = "no space left on device"
    await settle(driver)

    inst = (await client.get(f"/instances/{iid}", headers=headers)).json()
    assert inst["status"] == "failed"
    assert inst["failure_reason"] == "no space left on device"
    # Nothing to retry automatically, but the user can clean up.
    assert (await client.post(f"/instances/{iid}/start", headers=headers)).status_code == 409
    assert (await client.delete(f"/instances/{iid}", headers=headers)).status_code == 202
    await settle(driver)
    assert (await client.get(f"/instances/{iid}", headers=headers)).status_code == 404


async def test_an_unreachable_docker_is_not_the_instances_fault(
    client: AsyncClient, login: Login, driver: FakeDriver, settle: Settle
) -> None:
    iid, headers = await launch(client, login)

    driver.down = True
    assert await settle(driver) == 0
    assert (await client.get(f"/instances/{iid}", headers=headers)).json()[
        "status"
    ] == "provisioning"

    driver.down = False
    await settle(driver)
    assert (await client.get(f"/instances/{iid}", headers=headers)).json()["status"] == "running"


async def test_two_workers_never_create_the_same_container(
    client: AsyncClient, login: Login, driver: FakeDriver, sessions: Sessions
) -> None:
    iid, _ = await launch(client, login)
    driver.create_delay = 0.3

    results = await asyncio.gather(reconcile_one(sessions, driver), reconcile_one(sessions, driver))

    assert sorted(results) == [False, True]
    assert driver.creates == 1
    assert driver.containers[iid].running


async def test_a_busy_instance_does_not_hold_up_the_others(
    client: AsyncClient, login: Login, driver: FakeDriver, sessions: Sessions
) -> None:
    headers = await login("a@example.com")
    for label in ("web-1", "web-2"):
        await client.post("/instances", json={**BODY, "label": label}, headers=headers)
    driver.create_delay = 0.5

    started = time.monotonic()
    results = await asyncio.gather(reconcile_one(sessions, driver), reconcile_one(sessions, driver))
    elapsed = time.monotonic() - started

    assert all(results)
    assert driver.creates == 2
    # One after the other would take a full second. SKIP LOCKED lets the second worker move on.
    assert elapsed < 0.9


async def port_of(client: AsyncClient, headers: dict[str, str], iid: int) -> int | None:
    r = await client.get(f"/instances/{iid}", headers=headers)
    return r.json()["port"]  # type: ignore[no-any-return]


async def test_the_port_is_only_there_while_the_instance_runs(
    client: AsyncClient, login: Login, driver: FakeDriver, settle: Settle
) -> None:
    iid, headers = await launch(client, login)
    assert await port_of(client, headers, iid) is None

    await settle(driver)
    first = await port_of(client, headers, iid)
    assert first == driver.containers[iid].host_port

    await client.post(f"/instances/{iid}/stop", headers=headers)
    await settle(driver)
    assert await port_of(client, headers, iid) is None

    await client.post(f"/instances/{iid}/start", headers=headers)
    await settle(driver)
    again = await port_of(client, headers, iid)
    assert again is not None and again != first  # Docker hands out a new one on every start


async def test_the_port_follows_a_container_that_was_restarted_outside_kiln(
    client: AsyncClient, login: Login, driver: FakeDriver, settle: Settle, sessions: Sessions
) -> None:
    iid, headers = await launch(client, login)
    await settle(driver)
    before = await port_of(client, headers, iid)

    driver.restart(iid)
    assert await reconcile_one(sessions, driver, drift_seconds=0)

    after = await port_of(client, headers, iid)
    assert after == driver.containers[iid].host_port
    assert after != before
    # Same container, still running: not a status change, so no new event.
    assert await history(client, headers, iid) == ["provisioning", "running"]


async def test_each_user_gets_their_own_network(
    client: AsyncClient, login: Login, driver: FakeDriver, settle: Settle
) -> None:
    for email, label in (("a@example.com", "web-1"), ("b@example.com", "web-1")):
        headers = await login(email)
        await client.post("/instances", json={**BODY, "label": label}, headers=headers)
    await settle(driver)

    assert driver.networks == {"kiln-u1", "kiln-u2"}
    assert {s.label for s in driver.specs.values()} == {"web-1"}  # the same label in both
