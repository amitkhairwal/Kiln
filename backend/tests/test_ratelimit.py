import os
from collections.abc import Awaitable, Callable

import fakeredis
import pytest
from httpx import AsyncClient
from redis.asyncio import Redis
from redis.exceptions import ConnectionError as RedisConnectionError

from kiln import config
from kiln.ratelimit import check, take

pytestmark = pytest.mark.anyio

Login = Callable[[str], Awaitable[dict[str, str]]]


async def test_bucket_allows_a_burst_then_refills_at_the_set_rate(
    redis: fakeredis.FakeAsyncRedis,
) -> None:
    rate = (2, 1.0)  # a burst of 2, then one per second

    assert await take(redis, "k", rate, now=100.0) == 0
    assert await take(redis, "k", rate, now=100.0) == 0
    assert await take(redis, "k", rate, now=100.0) == pytest.approx(1.0)
    assert await take(redis, "k", rate, now=100.5) == pytest.approx(0.5)
    assert await take(redis, "k", rate, now=101.0) == 0
    assert await take(redis, "k", rate, now=101.0) == pytest.approx(1.0)


async def test_bucket_never_holds_more_than_its_burst(redis: fakeredis.FakeAsyncRedis) -> None:
    rate = (2, 1.0)
    await take(redis, "k", rate, now=0.0)

    # An hour of quiet does not bank an hour of tokens.
    assert await take(redis, "k", rate, now=3600.0) == 0
    assert await take(redis, "k", rate, now=3600.0) == 0
    assert await take(redis, "k", rate, now=3600.0) > 0


async def test_callers_have_separate_buckets(redis: fakeredis.FakeAsyncRedis) -> None:
    assert await take(redis, "a", (1, 0.01), now=0.0) == 0
    assert await take(redis, "a", (1, 0.01), now=0.0) > 0
    assert await take(redis, "b", (1, 0.01), now=0.0) == 0


async def test_api_answers_429_with_retry_after(
    client: AsyncClient, login: Login, monkeypatch: pytest.MonkeyPatch
) -> None:
    headers = await login("a@example.com")
    monkeypatch.setattr(config, "USER_RATE", (3, 0.01))  # 3 at once, then one per 100 s

    codes = [(await client.get("/me", headers=headers)).status_code for _ in range(5)]
    assert codes == [200, 200, 200, 429, 429]

    r = await client.get("/me", headers=headers)
    assert r.json() == {"errors": [{"reason": "Too many requests"}]}
    assert 90 <= int(r.headers["retry-after"]) <= 100


async def test_one_users_traffic_does_not_slow_another(
    client: AsyncClient, login: Login, monkeypatch: pytest.MonkeyPatch
) -> None:
    alice = await login("alice@example.com")
    bob = await login("bob@example.com")
    monkeypatch.setattr(config, "USER_RATE", (2, 0.01))

    for _ in range(5):
        await client.get("/me", headers=alice)

    assert (await client.get("/me", headers=alice)).status_code == 429
    assert (await client.get("/me", headers=bob)).status_code == 200


async def test_login_is_limited_per_address(
    client: AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(config, "AUTH_RATE", (3, 0.001))
    creds = {"email": "nobody@example.com", "password": "wrong password"}

    codes = [(await client.post("/auth/login", json=creds)).status_code for _ in range(5)]

    assert codes == [401, 401, 401, 429, 429]


async def test_requests_without_valid_credentials_are_not_charged_to_anyone(
    client: AsyncClient, login: Login, monkeypatch: pytest.MonkeyPatch
) -> None:
    headers = await login("a@example.com")
    monkeypatch.setattr(config, "USER_RATE", (1, 0.001))

    for _ in range(5):
        assert (await client.get("/me")).status_code == 401
    assert (await client.get("/me", headers=headers)).status_code == 200


class BrokenRedis:
    def register_script(self, _: str) -> object:
        raise RedisConnectionError("connection refused")


async def test_a_dead_redis_lets_requests_through() -> None:
    await check(BrokenRedis(), "k", (1, 1.0))  # type: ignore[arg-type]


@pytest.mark.skipif(
    "REDIS_TEST_URL" not in os.environ, reason="set REDIS_TEST_URL for a real Redis"
)
async def test_the_lua_script_on_a_real_redis() -> None:
    real = Redis.from_url(os.environ["REDIS_TEST_URL"])
    key = "rl:test:real-redis"
    await real.delete(key)
    try:
        rate = (2, 1.0)
        assert await take(real, key, rate, now=100.0) == 0
        assert await take(real, key, rate, now=100.0) == 0
        assert await take(real, key, rate, now=100.0) == pytest.approx(1.0)
        assert await take(real, key, rate, now=101.0) == 0
        assert await real.ttl(key) > 0
    finally:
        await real.delete(key)
        await real.aclose()
