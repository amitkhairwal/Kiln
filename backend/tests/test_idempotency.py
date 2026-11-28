import asyncio
from collections.abc import Awaitable, Callable

import pytest
from httpx import AsyncClient, Response
from sqlalchemy import func, select, text

from kiln import config
from kiln.models import Instance
from tests.conftest import Sessions

pytestmark = pytest.mark.anyio

Login = Callable[[str], Awaitable[dict[str, str]]]
BODY = {"label": "web-1", "plan_id": "kiln-nano", "image": "nginx"}


def post(
    client: AsyncClient, headers: dict[str, str], key: str | None, body: dict[str, str] = BODY
) -> Awaitable[Response]:
    extra = {"Idempotency-Key": key} if key else {}
    return client.post("/instances", json=body, headers={**headers, **extra})


async def instance_count(sessions: Sessions) -> int:
    async with sessions() as s:
        return await s.scalar(select(func.count()).select_from(Instance)) or 0


async def test_a_retry_gets_the_first_answer_and_no_second_instance(
    client: AsyncClient, login: Login, sessions: Sessions
) -> None:
    headers = await login("a@example.com")

    first = await post(client, headers, "k1")
    retry = await post(client, headers, "k1")

    assert first.status_code == retry.status_code == 202
    assert retry.json() == first.json()
    assert "idempotent-replayed" not in first.headers
    assert retry.headers["idempotent-replayed"] == "true"
    assert await instance_count(sessions) == 1


async def test_the_same_key_with_a_different_request_is_refused(
    client: AsyncClient, login: Login, sessions: Sessions
) -> None:
    headers = await login("a@example.com")
    await post(client, headers, "k1")

    r = await post(client, headers, "k1", {**BODY, "plan_id": "kiln-small"})

    assert r.status_code == 422
    assert "different request" in r.json()["errors"][0]["reason"]
    assert await instance_count(sessions) == 1


async def test_twenty_parallel_retries_make_one_instance(
    client: AsyncClient, login: Login, sessions: Sessions
) -> None:
    headers = await login("a@example.com")

    responses = await asyncio.gather(*(post(client, headers, "double-click") for _ in range(20)))

    assert {r.status_code for r in responses} == {202}
    assert len({r.json()["id"] for r in responses}) == 1
    assert sum("idempotent-replayed" in r.headers for r in responses) == 19
    assert await instance_count(sessions) == 1


async def test_keys_do_not_leak_between_users(client: AsyncClient, login: Login) -> None:
    alice = await login("alice@example.com")
    bob = await login("bob@example.com")

    a = (await post(client, alice, "same-key")).json()
    b = (await post(client, bob, "same-key")).json()

    assert a["id"] != b["id"]


async def test_a_replay_still_works_when_the_user_is_at_the_limit(
    client: AsyncClient, login: Login
) -> None:
    headers = await login("a@example.com")
    first = await post(client, headers, "k1")
    for n in range(1, config.MAX_INSTANCES_PER_USER):
        await post(client, headers, None, {**BODY, "label": f"web-{n + 1}"})
    assert (await post(client, headers, None, {**BODY, "label": "one-too-many"})).status_code == 403

    retry = await post(client, headers, "k1")

    assert retry.status_code == 202
    assert retry.json() == first.json()


async def test_an_expired_key_is_forgotten(
    client: AsyncClient, login: Login, sessions: Sessions
) -> None:
    headers = await login("a@example.com")
    first = (await post(client, headers, "k1")).json()
    await client.delete(f"/instances/{first['id']}", headers=headers)
    async with sessions() as s, s.begin():
        await s.execute(
            text("update idempotency_keys set created_at = now() - interval '25 hours'")
        )
        await s.execute(text("update instances set status = 'deleted'"))

    again = await post(client, headers, "k1")

    assert again.status_code == 202
    assert again.json()["id"] != first["id"]


async def test_no_key_means_no_deduplication(client: AsyncClient, login: Login) -> None:
    headers = await login("a@example.com")
    await post(client, headers, None)
    # No key to match on, so the unique label is what stops the duplicate.
    assert (await post(client, headers, None)).status_code == 409
