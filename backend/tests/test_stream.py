import asyncio
import json
from collections.abc import Awaitable, Callable
from typing import Any

import fakeredis
import pytest
from httpx import AsyncClient

from kiln import config
from kiln.main import app
from kiln.stats import channel, watch_key

pytestmark = pytest.mark.anyio

Headers = dict[str, str]


class Socket:
    """Talks to the app over ASGI in the test's own event loop, with no network.

    Starlette's TestClient runs the app in another thread, which the test's database and redis
    fixtures cannot be shared with.
    """

    def __init__(self, path: str) -> None:
        self.to_app: asyncio.Queue[dict[str, Any]] = asyncio.Queue()
        self.from_app: asyncio.Queue[dict[str, Any]] = asyncio.Queue()
        scope = {
            "type": "websocket",
            "path": path,
            "raw_path": path.encode(),
            "query_string": b"",
            "headers": [],
            "subprotocols": [],
            "scheme": "ws",
            "server": ("test", 80),
            "client": ("test", 1),
            "root_path": "",
            "asgi": {"version": "3.0"},
        }
        self.task = asyncio.create_task(app(scope, self.to_app.get, self.from_app.put))  # type: ignore[arg-type]
        self.to_app.put_nowait({"type": "websocket.connect"})

    async def event(self) -> dict[str, Any]:
        return await asyncio.wait_for(self.from_app.get(), 2)

    async def send(self, data: object) -> None:
        await self.to_app.put({"type": "websocket.receive", "text": json.dumps(data)})

    async def send_raw(self, text: str) -> None:
        await self.to_app.put({"type": "websocket.receive", "text": text})

    async def accepted(self) -> None:
        assert (await self.event())["type"] == "websocket.accept"

    async def closed_with(self) -> int:
        """The close code, skipping nothing: the next thing the app does must be a close."""
        event = await self.event()
        assert event["type"] == "websocket.close", event
        return int(event["code"])

    async def leave(self) -> None:
        await self.to_app.put({"type": "websocket.disconnect", "code": 1000})
        await asyncio.wait_for(self.task, 2)  # the handler must actually finish


async def make_instance(client: AsyncClient, headers: Headers) -> int:
    body = {"label": "web", "plan_id": "kiln-nano", "image": "nginx"}
    created = await client.post("/instances", json=body, headers=headers)
    assert created.status_code == 202, created.text
    return int(created.json()["id"])


def path(instance_id: int) -> str:
    return f"/instances/{instance_id}/stats"


async def test_a_wrong_token_is_refused(
    client: AsyncClient, login: Callable[[str], Awaitable[Headers]]
) -> None:
    iid = await make_instance(client, await login("a@example.com"))
    sock = Socket(path(iid))
    await sock.accepted()
    await sock.send({"token": "nope"})
    assert await sock.closed_with() == 4401


@pytest.mark.parametrize("first", ['{"hello": 1}', "not json", '{"token": 5}', "[]"])
async def test_a_bad_first_message_is_refused(
    client: AsyncClient, login: Callable[[str], Awaitable[Headers]], first: str
) -> None:
    iid = await make_instance(client, await login("a@example.com"))
    sock = Socket(path(iid))
    await sock.accepted()
    await sock.send_raw(first)
    assert await sock.closed_with() == 4401


async def test_silence_is_refused(
    client: AsyncClient,
    login: Callable[[str], Awaitable[Headers]],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from kiln.api import stream

    monkeypatch.setattr(stream, "AUTH_TIMEOUT_SECONDS", 0.1)
    iid = await make_instance(client, await login("a@example.com"))
    sock = Socket(path(iid))
    await sock.accepted()
    assert await sock.closed_with() == 4401


async def test_someone_elses_instance_looks_like_it_does_not_exist(
    client: AsyncClient, login: Callable[[str], Awaitable[Headers]]
) -> None:
    iid = await make_instance(client, await login("owner@example.com"))
    other = (await login("other@example.com"))["Authorization"].removeprefix("Bearer ")
    sock = Socket(path(iid))
    await sock.accepted()
    await sock.send({"token": other})
    assert await sock.closed_with() == 4404


async def test_an_instance_that_does_not_exist(
    client: AsyncClient, login: Callable[[str], Awaitable[Headers]]
) -> None:
    token = (await login("a@example.com"))["Authorization"].removeprefix("Bearer ")
    sock = Socket(path(999))
    await sock.accepted()
    await sock.send({"token": token})
    assert await sock.closed_with() == 4404


async def test_the_owner_gets_samples_and_keeps_the_watch_alive(
    client: AsyncClient,
    login: Callable[[str], Awaitable[Headers]],
    redis: fakeredis.FakeAsyncRedis,
) -> None:
    headers = await login("a@example.com")
    iid = await make_instance(client, headers)
    sock = Socket(path(iid))
    await sock.accepted()
    await sock.send({"token": headers["Authorization"].removeprefix("Bearer ")})

    # The watch key is how the worker finds out someone is looking.
    for _ in range(50):
        if await redis.exists(watch_key(iid)):
            break
        await asyncio.sleep(0.02)
    assert await redis.ttl(watch_key(iid)) > 0

    await redis.publish(channel(iid), json.dumps({"running": True, "cpu_percent": 3.5}))
    event = await sock.event()
    assert event["type"] == "websocket.send"
    assert json.loads(event["text"]) == {"running": True, "cpu_percent": 3.5}
    await sock.leave()


async def test_an_api_key_works_too(
    client: AsyncClient,
    login: Callable[[str], Awaitable[Headers]],
    redis: fakeredis.FakeAsyncRedis,
) -> None:
    headers = await login("a@example.com")
    iid = await make_instance(client, headers)
    key = (await client.post("/api-keys", json={"name": "ci"}, headers=headers)).json()["key"]
    sock = Socket(path(iid))
    await sock.accepted()
    await sock.send({"token": key})
    for _ in range(50):
        if await redis.exists(watch_key(iid)):
            break
        await asyncio.sleep(0.02)
    assert await redis.exists(watch_key(iid))
    await sock.leave()


async def test_samples_for_other_instances_are_not_forwarded(
    client: AsyncClient,
    login: Callable[[str], Awaitable[Headers]],
    redis: fakeredis.FakeAsyncRedis,
) -> None:
    headers = await login("a@example.com")
    mine = await make_instance(client, headers)
    sock = Socket(path(mine))
    await sock.accepted()
    await sock.send({"token": headers["Authorization"].removeprefix("Bearer ")})
    for _ in range(50):
        if await redis.exists(watch_key(mine)):
            break
        await asyncio.sleep(0.02)

    await redis.publish(channel(mine + 1), json.dumps({"running": True, "secret": 1}))
    await redis.publish(channel(mine), json.dumps({"running": True, "mine": 1}))

    assert json.loads((await sock.event())["text"]) == {"running": True, "mine": 1}
    await sock.leave()


async def test_a_rate_limited_user_is_turned_away(
    client: AsyncClient,
    login: Callable[[str], Awaitable[Headers]],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    headers = await login("a@example.com")
    iid = await make_instance(client, headers)
    monkeypatch.setattr(config, "USER_RATE", (1, 0.0001))
    token = headers["Authorization"].removeprefix("Bearer ")
    assert (await client.get("/instances", headers=headers)).status_code == 200  # uses the one
    sock = Socket(path(iid))
    await sock.accepted()
    await sock.send({"token": token})
    assert await sock.closed_with() == 4429
