import asyncio
from collections.abc import Awaitable, Callable

import pytest
from httpx import AsyncClient, Response
from sqlalchemy import func, select

from kiln import config
from kiln.driver import Driver
from kiln.models import Instance
from tests.conftest import Sessions
from tests.fake_driver import FakeDriver

pytestmark = pytest.mark.anyio

Login = Callable[[str], Awaitable[dict[str, str]]]
Settle = Callable[[Driver], Awaitable[int]]


def launch(client: AsyncClient, headers: dict[str, str], n: int) -> Awaitable[Response]:
    body = {"label": f"web-{n}", "plan_id": "kiln-nano", "image": "nginx"}
    return client.post("/instances", json=body, headers=headers)


async def test_fifty_parallel_requests_cannot_get_past_the_limit(
    client: AsyncClient, login: Login, sessions: Sessions
) -> None:
    headers = await login("a@example.com")

    responses = await asyncio.gather(*(launch(client, headers, n) for n in range(50)))

    codes = sorted(r.status_code for r in responses)
    assert codes == [202] * config.MAX_INSTANCES_PER_USER + [403] * (
        50 - config.MAX_INSTANCES_PER_USER
    )
    async with sessions() as s:
        stored = await s.scalar(select(func.count()).select_from(Instance))
    assert stored == config.MAX_INSTANCES_PER_USER


async def test_the_limit_is_per_user(client: AsyncClient, login: Login) -> None:
    alice = await login("alice@example.com")
    bob = await login("bob@example.com")
    for n in range(config.MAX_INSTANCES_PER_USER):
        assert (await launch(client, alice, n)).status_code == 202

    refused = await launch(client, alice, 99)
    assert refused.status_code == 403
    assert refused.json()["errors"][0]["reason"] == "Instance limit reached (5)"
    assert (await launch(client, bob, 0)).status_code == 202


async def test_deleting_frees_a_slot_only_once_it_is_gone(
    client: AsyncClient, login: Login, driver: FakeDriver, settle: Settle
) -> None:
    headers = await login("a@example.com")
    ids = [(await launch(client, headers, n)).json()["id"] for n in range(5)]
    await settle(driver)

    await client.delete(f"/instances/{ids[0]}", headers=headers)
    # Still there until the worker has removed its container.
    assert (await launch(client, headers, 10)).status_code == 403

    await settle(driver)
    assert (await launch(client, headers, 10)).status_code == 202
