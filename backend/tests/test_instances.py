from collections.abc import Awaitable, Callable

import pytest
from httpx import AsyncClient
from sqlalchemy import select

from kiln.driver import Driver
from kiln.models import Instance
from tests.conftest import Sessions
from tests.fake_driver import FakeDriver

pytestmark = pytest.mark.anyio

Login = Callable[[str], Awaitable[dict[str, str]]]
Settle = Callable[[Driver], Awaitable[int]]
BODY = {"label": "web-1", "plan_id": "kiln-nano", "image": "nginx"}


async def create(
    client: AsyncClient, headers: dict[str, str], **override: str
) -> dict[str, object]:
    r = await client.post("/instances", json={**BODY, **override}, headers=headers)
    assert r.status_code == 202, r.text
    return r.json()  # type: ignore[no-any-return]


async def test_create_returns_provisioning_and_logs_it(client: AsyncClient, login: Login) -> None:
    headers = await login("a@example.com")
    inst = await create(client, headers)
    assert inst["status"] == "provisioning"

    events = (await client.get(f"/instances/{inst['id']}/events", headers=headers)).json()
    assert [(e["from_status"], e["to_status"]) for e in events["data"]] == [(None, "provisioning")]


@pytest.mark.parametrize(
    ("override", "field"),
    [
        ({"plan_id": "kiln-huge"}, "plan_id"),
        ({"image": "ubuntu"}, "image"),
        ({"label": "x"}, "label"),
        ({"label": "has space"}, "label"),
    ],
)
async def test_bad_input_names_the_field(
    client: AsyncClient, login: Login, override: dict[str, str], field: str
) -> None:
    headers = await login("a@example.com")
    r = await client.post("/instances", json={**BODY, **override}, headers=headers)
    assert r.status_code == 422
    assert r.json()["errors"][0]["field"] == field


async def test_needs_auth(client: AsyncClient) -> None:
    assert (await client.post("/instances", json=BODY)).status_code == 401
    assert (await client.get("/instances")).status_code == 401


async def test_label_is_unique_per_user_not_globally(client: AsyncClient, login: Login) -> None:
    alice = await login("alice@example.com")
    bob = await login("bob@example.com")
    await create(client, alice)
    await create(client, bob)

    r = await client.post("/instances", json=BODY, headers=alice)
    assert r.status_code == 409
    assert r.json()["errors"][0]["field"] == "label"


async def test_other_users_instance_looks_missing(client: AsyncClient, login: Login) -> None:
    alice = await login("alice@example.com")
    bob = await login("bob@example.com")
    inst = await create(client, alice)
    url = f"/instances/{inst['id']}"

    assert (await client.get("/instances", headers=bob)).json()["results"] == 0
    for r in (
        await client.get(url, headers=bob),
        await client.get(f"{url}/events", headers=bob),
        await client.post(f"{url}/stop", headers=bob),
        await client.post(f"{url}/start", headers=bob),
        await client.delete(url, headers=bob),
    ):
        assert r.status_code == 404
    assert (await client.get(url, headers=alice)).status_code == 200


async def test_start_and_stop_respect_the_current_status(
    client: AsyncClient, login: Login, driver: FakeDriver, settle: Settle
) -> None:
    headers = await login("a@example.com")
    url = f"/instances/{(await create(client, headers))['id']}"

    # Still provisioning: neither action applies yet.
    for action in ("start", "stop"):
        r = await client.post(f"{url}/{action}", headers=headers)
        assert r.status_code == 409
        assert (
            r.json()["errors"][0]["reason"] == f"Cannot {action} an instance that is provisioning"
        )

    await settle(driver)
    assert (await client.post(f"{url}/start", headers=headers)).status_code == 409

    r = await client.post(f"{url}/stop", headers=headers)
    assert (r.status_code, r.json()["status"]) == (202, "shutting_down")
    assert (await client.post(f"{url}/stop", headers=headers)).status_code == 409

    await settle(driver)
    assert (await client.get(url, headers=headers)).json()["status"] == "stopped"
    r = await client.post(f"{url}/start", headers=headers)
    assert r.json()["status"] == "booting"
    await settle(driver)
    assert (await client.get(url, headers=headers)).json()["status"] == "running"


async def test_delete_hides_the_instance_and_frees_the_label(
    client: AsyncClient, login: Login, driver: FakeDriver, settle: Settle
) -> None:
    headers = await login("a@example.com")
    inst = await create(client, headers)
    await settle(driver)

    r = await client.delete(f"/instances/{inst['id']}", headers=headers)
    assert (r.status_code, r.json()["status"]) == (202, "deleting")
    assert (await client.delete(f"/instances/{inst['id']}", headers=headers)).status_code == 409

    await settle(driver)
    assert driver.containers == {}
    assert (await client.get(f"/instances/{inst['id']}", headers=headers)).status_code == 404
    assert (await client.get("/instances", headers=headers)).json()["results"] == 0
    await create(client, headers)  # same label again


async def test_events_are_the_full_history_newest_first(
    client: AsyncClient, login: Login, driver: FakeDriver, settle: Settle
) -> None:
    headers = await login("a@example.com")
    inst = await create(client, headers)
    await settle(driver)
    await client.post(f"/instances/{inst['id']}/stop", headers=headers)
    await settle(driver)

    events = (await client.get(f"/instances/{inst['id']}/events", headers=headers)).json()["data"]
    assert [e["to_status"] for e in events] == [
        "stopped",
        "shutting_down",
        "running",
        "provisioning",
    ]


async def test_api_says_busy_while_the_worker_holds_the_row(
    client: AsyncClient, login: Login, sessions: Sessions
) -> None:
    headers = await login("a@example.com")
    inst = await create(client, headers)

    async with sessions() as other, other.begin():
        await other.execute(select(Instance).where(Instance.id == inst["id"]).with_for_update())
        r = await client.post(f"/instances/{inst['id']}/stop", headers=headers)
    assert r.status_code == 409
    assert "busy" in r.json()["errors"][0]["reason"]
